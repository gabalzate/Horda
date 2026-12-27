"""T010, T012, T013 y T042. Simulación, reserva y comparación de originales."""

from datetime import timedelta
from itertools import permutations
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

from django.db import IntegrityError, connection
from django.test.html import parse_html

from pruebas.comparacion_ronda import (
    accepted_correction, change_pair, check_evidence, check_fields, check_live_summary, check_pair,
    check_unrelated_events, proposal_tokens, reserved, switch_pair_to_english, three_proposals,
)
from pruebas.idioma_case import elements, language_destination, switch_language
from pruebas.portal_case import check, client, setup


def sample_admin():
    """Preparar la ronda sin registrar cuentas. Las lecturas usan visitantes anónimos."""
    return SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True)


def simulated_projects(user):
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import public_round, simulate_proposals

    question = "¿Qué recorrido conviene comparar?"
    left, right = [activate(user=user, question=question, context=place)
                   for place in ("Circuito de los Sauces", "Circuito de las Acacias")]
    with check.assertRaises(ValueError):
        simulate_proposals(left.pk, right.root_id, version=right.root.version)
    for invalid in (True, "1", 2):
        with check.assertRaises(ValueError):
            simulate_proposals(left.pk, left.root_id, version=invalid)
    stored = set()
    for own, other in ((left, right), (right, left)):
        args = own.pk, own.root_id
        records = timeline(own.pk)
        check.assertEqual(records.get().kind, "round.start")
        numbers = simulate_proposals(*args, version=own.root.version)
        connection.close()
        check.assertEqual(simulate_proposals(*args, version=own.root.version), numbers)
        check.assertEqual(list(records.values_list("kind", flat=True)),
                          ["round.start", "round.initial", "round.initial"])
        pair = list(records.filter(kind="round.initial").select_related("event"))
        check.assertEqual(tuple(row.sequence for row in pair), numbers)
        check.assertEqual([row.actor_id for row in pair], ["Atlas (simulado)", "Nara (simulada)"])
        for field in ("general_objective", "specific_objectives", "assumptions", "branches"):
            check.assertNotEqual(pair[0].data[field], pair[1].data[field])
        for count, row in enumerate(pair, 1):
            check.assertEqual((row.event.project_id, row.event_id, row.event.version),
                              (own.pk, own.root_id, own.root.version))
            check.assertIn(question, row.data["general_objective"])
            check.assertIn(own.context, " ".join(row.data["sources"]))
            check.assertNotIn(other.context, json.dumps(row.data, ensure_ascii=False))
            public = public_round(*args, until=row.sequence)
            check.assertEqual((public["count"], public["proposals"]), (count, []))
            stored.add(row.pk)
        check.assertIsNone(public_round(own.pk, other.root_id))
    check.assertEqual(len(stored), 4)
    print("2 proyectos homónimos · 4 depósitos separados · 0 aperturas")


def simulated_opening(user):
    """Nara llega primero. Las publicaciones conservan el orden de llegada y el corte."""
    from pruebas.asignacion_aportes_case import simultaneous
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.criterios import trial_proposals
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.rondas import propose, public_round, reveal, simulate_proposals, simulate_reveal

    project = activate(user=user, question="¿Cómo comparar dos rutas?", context="Parque de los Cedros")
    args = project.pk, project.root_id
    records = timeline(project.pk)
    start = records.get()
    empty = public_round(*args, with_milestones=True)
    node = snapshot(project.pk).nodes[project.root.question_id]
    drafts = trial_proposals(node, criteria=start.data["criteria"], background=start.data["background"])
    tokens = proposal_tokens(drafts)
    actor, content = drafts[1]
    first = propose(*args, actor_id=actor, proposal=content)
    with check.assertRaises(ValueError):
        simulate_reveal(*args, version=node["version"])
    check.assertEqual(records.last(), first)
    check.assertEqual(reserved(project, 1, tokens), dict(empty, count=1))
    connection.close()
    receipts = simulate_proposals(*args, version=node["version"])
    left, right = records.filter(kind="round.initial")
    check.assertEqual(left.pk, first.pk)
    check.assertEqual(((left.actor_id, left.data), (right.actor_id, right.data)), drafts[::-1])
    numbers = left.sequence, right.sequence
    check.assertEqual(receipts, numbers[::-1])
    # R05. Reenviar el original simulado por la entrada ordinaria no autoriza su apertura.
    saved = list(records.values())
    check.assertEqual(propose(*args, actor_id=right.actor_id, proposal=right.data).pk, right.pk)
    check.assertEqual(list(records.values()), saved)
    for invalid in (True, "1", 2):
        with check.assertRaises(ValueError):
            simulate_reveal(*args, version=invalid)
    check.assertEqual(reserved(project, 2, tokens), dict(empty, count=2))
    opening, other = simultaneous(lambda _: simulate_reveal(*args, version=node["version"]), range(2))
    check.assertEqual(other.pk, opening.pk)
    check.assertEqual(opening.data, {"sequences": list(numbers)})
    opened = public_round(*args, until=opening.sequence, with_milestones=True)
    check.assertEqual(opened["opening"], dict(sequence=opening.sequence, date=opening.occurred_at))
    check.assertEqual(opened["proposals"], [dict(actor=row.actor_id, sequence=row.sequence, proposal=row.data)
                                            for row in (left, right)])
    check.assertNotIn("decision", opened)
    connection.close()
    check.assertEqual(public_round(*args, with_milestones=True), opened)
    check.assertEqual(simulate_reveal(*args, version=node["version"]).pk, opening.pk)
    check.assertEqual(reveal(*args, actor_id="coordinador", reason="Reintento").pk, opening.pk)
    check.assertEqual(propose(*args, actor_id=right.actor_id, proposal=right.data).pk, right.pk)
    check.assertEqual(simulate_proposals(*args, version=node["version"]), receipts)
    check.assertEqual(list(records), [start, first, right, opening])
    for count, number in enumerate(numbers, 1):
        check.assertEqual(reserved(project, count, tokens + [opening.reason], number), dict(empty, count=count))
    for locale in ("es", "en"):
        response = client().get(f"/p/{project.pk}/", {"vista": "red"}, HTTP_ACCEPT_LANGUAGE=locale)
        check.assertEqual(response.status_code, 200)
        page = parse_html(response.content.decode())
        panel = check_pair(page, *numbers)
        check_fields(panel, left, right, ["different", "different", "partial", "different", "common"],
                     english=locale == "en")
        for row in (left, right):
            author, = elements(panel, id=f"autor-{row.sequence}")
            check.assertIn(row.actor_id, author)
            item, = elements(page, id=f"actividad-{row.sequence}")
            instant, = elements(item, "a", **{"class": "instant"})
            check.assertEqual(parse_qs(urlsplit(dict(instant.attributes)["href"]).query)["corte"],
                              [str(opening.sequence)])
            check.assertTrue(any(elements(instant, "time", datetime=opening.occurred_at.isoformat())))


def simulation_limits(user):
    from unittest.mock import patch
    from django.core.exceptions import PermissionDenied
    from servidor.administracion.configuracion import effective_settings
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.rondas import propose, simulate_discussion, simulate_proposals, simulate_reveal

    settings = effective_settings()
    settings["trial"]["simulated_agents"] = False
    with patch("servidor.administracion.proyectos.effective_settings", return_value=settings):
        disabled = activate(user=user, question="¿Cómo se mide el trayecto?")
    steps = (simulate_proposals, simulate_reveal, simulate_discussion)
    for step in steps:
        with check.assertRaises(PermissionDenied):
            step(disabled.pk, disabled.root_id, version=1)
    check.assertEqual(timeline(disabled.pk).get().kind, "round.start")

    project = activate(user=user, question="¿Qué condiciones tiene la ruta?")
    args = project.pk, project.root_id
    original = propose(*args, actor_id="Nara (simulada)", proposal=dict(
        general_objective="Medir la pendiente", specific_objectives=["Localizar los tramos"],
        assumptions=[], sources=[]))
    with check.assertRaisesRegex(ValueError, "propuesta inicial se conserva"):
        simulate_proposals(*args, version=1)
    check.assertEqual(timeline(project.pk).filter(kind="round.initial").get(), original)
    propose(*args, actor_id="Vega", proposal=dict(original.data, general_objective="Medir la distancia"))
    with check.assertRaises(ValueError):
        simulate_reveal(*args, version=1)
    with check.assertRaises(ValueError):
        simulate_reveal(project.pk, disabled.root_id, version=1)
    # El nombre de un agente por sí solo no identifica la propuesta de ensayo.
    propose(*args, actor_id="Atlas (simulado)", proposal=original.data)
    opening = simulate_reveal(*args, version=1)
    with check.assertRaisesRegex(ValueError, "dos propuestas de ensayo"):
        simulate_discussion(*args, version=1)
    check.assertEqual(timeline(project.pk).last(), opening)
    for kind, data, error in (("project.pause", {}, PermissionDenied),
                              ("project.finish", {}, PermissionDenied),
                              ("trial.result", {"state": "confirmed"}, ValueError)):
        blocked = activate(user=user, question="¿Qué condiciones tiene la ruta?")
        simulate_proposals(blocked.pk, blocked.root_id, version=1)
        with editing(blocked.pk) as locked:
            change = append(locked, blocked.root_id, kind=kind, actor_id="sistema",
                            reason="Intervención ficticia", data=data)
        for step in steps:
            with check.assertRaises(error):
                step(blocked.pk, blocked.root_id, version=blocked.root.version)
        check.assertEqual(timeline(blocked.pk).last(), change)


def ordinary_proposals(user):
    """Dos originales libres y reservados, con y sin subpreguntas."""
    from django.core.exceptions import PermissionDenied
    from pruebas.panel_case import pause
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import propose, reveal

    project = activate(user=user, question="¿Qué horario tiene la biblioteca de ensayo?")
    args = project.pk, project.root_id
    records = timeline(project.pk)
    free = dict(general_objective="Registrar las franjas de apertura", specific_objectives=["Anotar cada franja"],
                assumptions=[], sources=[])
    branched = dict(free, general_objective="Contrastar el horario publicado con el observado",
                    branches=[dict(text="¿Cambia el horario en festivos?", contribution="Separar los días especiales")])
    for actor in (None, "", "  ", "Brisa\0", 7):
        with check.assertRaises(ValueError):
            propose(*args, actor_id=actor, proposal=free)
    for actor in (" Brisa", "sistema"):
        with check.assertRaises(PermissionDenied):
            propose(*args, actor_id=actor, proposal=free)
    for invalid in (dict(free, branches=None), dict(free, branches=[dict(text="¿Y los sábados?")]),
                    dict(free, consensus=True)):
        with check.assertRaises(ValueError):
            propose(*args, actor_id="Brisa", proposal=invalid)
    check.assertEqual(records.get().kind, "round.start")
    first = propose(*args, actor_id="Brisa", proposal=free)
    second = propose(*args, actor_id="Ciro", proposal=branched)
    check.assertEqual(((first.actor_id, first.data), (second.actor_id, second.data)),
                      (("Brisa", free), ("Ciro", branched)))
    connection.close()
    for row, content in ((first, free), (second, branched)):
        retry = propose(*args, actor_id=row.actor_id, proposal=json.loads(json.dumps(content)))
        check.assertEqual((retry.pk, retry.sequence, retry.reason, retry.occurred_at, retry.data),
                          (row.pk, row.sequence, row.reason, row.occurred_at, row.data))
    with check.assertRaisesRegex(ValueError, "se conserva"):
        propose(*args, actor_id="Brisa", proposal=dict(free, branches=[]))
    check.assertEqual(list(records.values_list("kind", flat=True)), ["round.start", "round.initial", "round.initial"])
    reserved(project, 2, proposal_tokens([(row.actor_id, row.data) for row in (first, second)]))
    pause(project, user, "pause")
    saved = list(records.values())
    check.assertEqual(propose(*args, actor_id="Brisa", proposal=free), first)
    with check.assertRaises(PermissionDenied):
        propose(*args, actor_id="Dara", proposal=free)
    with check.assertRaises(PermissionDenied):
        reveal(*args, actor_id="coordinador", reason="Dos propuestas en pausa")
    check.assertEqual(list(records.values()), saved)
    other = activate(user=user, question="¿Qué horario tiene el archivo?")
    with check.assertRaises(ValueError):
        propose(other.pk, project.root_id, actor_id="Dara", proposal=free)
    check.assertEqual(timeline(other.pk).get().kind, "round.start")


def activity_round(user):
    """Dos originales v2 por la entrada ordinaria, apertura conjunta, crítica y recuperación."""
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import discuss, propose, public_round, reveal

    project = activate(user=user, question="¿Cuánto tarda la limpieza de la sala de ensayo?")
    args = project.pk, project.root_id
    records = timeline(project.pk)
    base = dict(general_objective="Medir la duración de la limpieza",
                specific_objectives=["Cronometrar cada fase", "Contrastar los turnos"],
                assumptions=["Una única sala ficticia"], sources=["Planilla ficticia L1"])
    first = dict(base, schema_version=2, activities=[
        dict(objective_index=0, text="Registrar inicio y fin de cada fase", criterion="Dos tomas por fase"),
        dict(objective_index=1, text="Repetir la toma por la mañana y por la tarde",
             criterion="El mismo protocolo en ambos turnos")])
    second = dict(base, general_objective="Estimar el tiempo de limpieza por superficie",
                  sources=["Plano ficticio P2"], schema_version=2, activities=[
                      dict(objective_index=0, text="Medir la superficie de cada zona",
                           criterion="Plano con escala verificada")])
    outside = dict(first["activities"][0], objective_index=2)
    for invalid in (dict(base, activities=first["activities"]), dict(first, schema_version=1),
                    dict(first, activities=[]), dict(first, activities=[outside])):
        with check.assertRaises(ValueError):
            propose(*args, actor_id="Brisa", proposal=invalid)
    check.assertEqual(records.get().kind, "round.start")

    left = propose(*args, actor_id="Brisa", proposal=first)
    check.assertEqual(left.data, first)
    check.assertEqual(propose(*args, actor_id="Brisa", proposal=first).pk, left.pk)
    with check.assertRaisesRegex(ValueError, "Faltan propuestas independientes"):
        reveal(*args, actor_id="coordinador", reason="Una sola propuesta")
    reserved(project, 1, proposal_tokens([("Brisa", first)]))
    right = propose(*args, actor_id="Ciro", proposal=second)
    connection.close()
    retry = propose(*args, actor_id="Ciro", proposal=json.loads(json.dumps(second)))
    check.assertEqual((retry.pk, retry.sequence, retry.data), (right.pk, right.sequence, second))
    for change in (dict(activities=first["activities"]), dict(schema_version=None)):
        with check.assertRaises(ValueError):
            propose(*args, actor_id="Ciro", proposal=dict(second, **change))
    saved = list(records.values())
    drafts = [("Brisa", first), ("Ciro", second)]
    tokens = proposal_tokens(drafts)
    reserved(project, 2, tokens)
    with check.assertRaises(ValueError):
        discuss(*args, actor_id="Brisa", target=right.sequence, action="refutar", scope="metodo",
                comment="Antes de abrir", evidence="Sin apertura")
    check.assertEqual(list(records.values()), saved)

    opening = reveal(*args, actor_id="coordinador", reason="Dos originales con actividades")
    check.assertEqual(opening.data, {"sequences": [left.sequence, right.sequence]})
    connection.close()
    check.assertEqual(reveal(*args, actor_id="coordinador", reason="Reintento").pk, opening.pk)
    with check.assertRaises(ValueError):
        propose(*args, actor_id="Iris", proposal=first)
    objection = discuss(*args, actor_id="Brisa", target=right.sequence, action="refutar", scope="metodo",
                        comment="La superficie no basta sin contar el mobiliario",
                        evidence="Inventario ficticio I3 · doce mesas plegables")
    extension = discuss(*args, actor_id="Ciro", target=left.sequence, action="ampliar",
                        comment="Añadir el turno de noche", evidence="Calendario ficticio C4")
    debate = public_round(*args, with_milestones=True)
    check.assertEqual([(p["actor"], p["proposal"]) for p in debate["proposals"]], drafts)
    check.assertEqual([c["sequence"] for c in debate["comments"]], [objection.sequence, extension.sequence])
    check.assertEqual(public_round(*args, until=opening.sequence)["comments"], [])
    check_activity_comparison(debate, base, objection)

    for locale in ("es", "en"):
        response = client().get(f"/p/{project.pk}/", {"vista": "red", "corte": extension.sequence},
                                HTTP_ACCEPT_LANGUAGE=locale)
        check.assertEqual(response.status_code, 200)
        panel = check_pair(parse_html(response.content.decode()), left.sequence, right.sequence, fields=7)
        check_fields(panel, left, right,
                     ["different", "common", "missing", "common", "different", "different", "different"],
                     english=locale == "en")
        check.assertNotIn("What it would contribute" if locale == "en" else "Qué aportaría", panel)
        check.assertIn("Specific objective ·" if locale == "en" else "Objetivo específico ·", panel)
        check.assertIn("Activity ·" if locale == "en" else "Actividad ·", panel)
    reserved(project, 2, tokens, opening.sequence - 1)
    check_hidden_round(user, drafts)
    print("2 originales O07 v2 · 1 apertura · 1 objeción · 1 ampliación · 7 filas")


def contrasted_round(user):
    """T012, T013 y T028. Redacciones equivalentes y datos contradictorios sin fabricar consenso."""
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.criterios import relate_claims
    from servidor.investigacion.rondas import compare_proposals, discuss, propose, public_round, reveal

    project = activate(user=user, question="¿Cuánto dura un turno en la sala de ensayo?")
    args = project.pk, project.root_id
    records = timeline(project.pk)
    base = dict(specific_objectives=["Cronometrar el turno"], sources=["Registro ficticio R7"])
    drafts = [
        ("Vega", dict(base, general_objective="Medir la duración del turno",
                      assumptions=["Duración del turno = 90 min · Sala A · 2026-03-02"])),
        ("Lira", dict(base, general_objective="Estimar cuánto tarda cada turno",
                      assumptions=["duracion del turno = 1,5 h · sala a · 2026-03-02",
                                   "Duración del turno = 90 minutos · Sala A · 2026-03-02"])),
        ("Iris", dict(base, general_objective="Contrastar la duración publicada",
                      assumptions=["Duración del turno = 2 h · Sala A · 2026-03-02",
                                   "Duración del turno = 2 h · Sala B · 2026-03-02"])),
    ]
    rows = [propose(*args, actor_id=actor, proposal=content) for actor, content in drafts]
    first, second, third = rows
    reserved(project, 3, proposal_tokens(drafts))
    opening = reveal(*args, actor_id="coordinador", reason="Tres originales con datos contrastables")
    check.assertEqual(opening.data["sequences"], [row.sequence for row in rows])
    # Los dos supuestos equivalentes de Lira son objetables por separado.
    for missing in ("assumptions[2]", "activities[0].text", "assumptions[-1]", True):
        with check.assertRaisesRegex(ValueError, "dato citado"):
            discuss(*args, actor_id="Iris", target=second.sequence, target_field=missing, action="refutar",
                    scope="metodo", comment="Referencia incorrecta", evidence="Registro de prueba")
    objection = discuss(*args, actor_id="Iris", target=second.sequence, action="refutar", scope="metodo",
                        target_field="assumptions[1]",
                        comment="La hora y media no coincide con el registro de la sala A",
                        evidence="Duración del turno = 2 h · Sala A · 2026-03-02")
    # Reformular es otro registro con su propia fecha. El original no cambia.
    reformulation = discuss(*args, actor_id="Vega", target=first.sequence, action="corregir",
                            comment="Precisar la medición de la semana siguiente",
                            evidence="Duración del turno = 95 min · Sala A · 2026-03-09")
    with check.assertRaisesRegex(ValueError, "se conserva"):
        propose(*args, actor_id="Vega", proposal=dict(drafts[0][1], assumptions=[reformulation.data["evidence"]]))
    saved = list(records.values())

    debate = public_round(*args, with_milestones=True)
    check.assertEqual([(p["actor"], p["proposal"]) for p in debate["proposals"]], drafts)
    comparison = compare_proposals(debate, (str(first.sequence), str(second.sequence)))
    contrasts = comparison["contrasts"]
    check.assertEqual(contrasts["invalid"], [])
    shared, room, later = contrasts["groups"]
    check.assertEqual([m["sequence"] for m in shared["members"]],
                      [first.sequence, second.sequence, second.sequence, third.sequence, objection.sequence])
    check.assertEqual([m["text"] for m in shared["members"]],
                      [drafts[0][1]["assumptions"][0], *drafts[1][1]["assumptions"],
                       drafts[2][1]["assumptions"][0], objection.data["evidence"]])
    check.assertEqual([m["actor"] for m in shared["members"]], ["Vega", "Lira", "Lira", "Iris", "Iris"])
    check.assertEqual([m["field"] for m in shared["members"]],
                      ["assumptions[0]", "assumptions[0]", "assumptions[1]", "assumptions[0]", "evidence"])
    check.assertEqual(shared["status"], "contradictoria")
    check.assertEqual([(v["canonical"], v["sequences"]) for v in shared["values"]],
                      [("90", [first.sequence, second.sequence, second.sequence]),
                       ("120", [third.sequence, objection.sequence])])
    equivalent = relate_claims(shared["members"][0]["claim"], shared["members"][1]["claim"])
    check.assertEqual(equivalent, dict(status="equivalente", differences=["redaccion", "unidad", "valor"]))
    citation = shared["members"][-1]
    cited = [m for m in shared["members"] if (m["sequence"], m["field"]) ==
             (citation["target"], citation["target_field"])]
    check.assertEqual(cited, [shared["members"][2]])
    for key in ("consensus", "selected", "adopted", "majority"):
        check.assertNotIn(key, shared)
    check.assertEqual(([m["sequence"] for m in room["members"]], room["status"]), ([third.sequence], "unica"))
    check.assertEqual(([m["sequence"] for m in later["members"]], later["members"][0]["target"]),
                      ([reformulation.sequence], first.sequence))
    check.assertEqual(shared["related"], [dict(group=1, differences=["alcance"]),
                                          dict(group=2, differences=["fecha"])])

    evidence = {group["card"]["sequence"]: group for group in comparison["evidence"]}
    check.assertEqual([c["sequence"] for c in evidence[second.sequence]["against"]], [objection.sequence])
    check.assertEqual(evidence[first.sequence]["against"], [])
    check.assertEqual([c["sequence"] for c in evidence[first.sequence]["changes"]], [reformulation.sequence])
    pending = {c["sequence"]: c for c in debate["comments"]}[objection.sequence]
    check.assertEqual(pending["target_field"], "assumptions[1]")
    check.assertEqual(pending["objection_status"]["state"], "pendiente")
    check.assertEqual(list(records.values()), saved)

    # En el resumen solo intervienen los originales del par y de la misma sala y fecha.
    for other, titles, values in (
        (second, ("Resultado equivalente", "Equivalent result"), second.data["assumptions"]),
        (third, ("Discrepancia en deliberación", "Disagreement under discussion"), third.data["assumptions"][:1]),
    ):
        query = dict(vista="red", primera=first.sequence, segunda=other.sequence)
        citations = [f'{first.sequence} · {first.data["assumptions"][0]}']
        citations.extend(f"{other.sequence} · {value}" for value in values)
        for locale, title in zip(("es", "en"), titles, strict=True):
            response = client().get(f"/p/{project.pk}/", query, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual(response.status_code, 200)
            panel = check_pair(parse_html(response.content.decode()), first.sequence, other.sequence)
            check_fields(panel, first, other, ["different", "common", "missing", "different", "common"],
                         english=locale == "en", contrasts=[(title, " · ".join(citations))])
    reserved(project, 3, proposal_tokens(drafts), opening.sequence - 1)
    check.assertEqual(list(records.values()), saved)
    print("3 originales · 1 grupo contradictorio · 2 redacciones equivalentes · 1 objeción · 1 reformulación")


def check_activity_comparison(debate, base, objection):
    from servidor.investigacion.rondas import compare_proposals

    comparison = compare_proposals(debate)
    check.assertTrue(comparison["has_objection"])
    against, = [g for g in comparison["evidence"] if g["card"]["sequence"] == objection.data["target"]]
    check.assertEqual([c["sequence"] for c in against["against"]], [objection.sequence])

    def rows(left, right):
        pair = [dict(actor="A", sequence=1, proposal=left), dict(actor="B", sequence=2, proposal=right)]
        return compare_proposals(dict(proposals=pair, comments=[]))["rows"]

    first = debate["proposals"][0]["proposal"]
    check.assertEqual(len(rows(base, base)), 5)
    check.assertEqual([r["status"] for r in rows(base, first)[5:]], ["missing", "missing"])
    claim = "Tiempo = 2 h · Sala B · 2026-03"
    activity = dict(objective_index=0, text=claim, criterion=claim)
    pair = [dict(sequence=1, proposal=dict(first, activities=[activity, activity])),
            dict(sequence=2, proposal=base)]
    group, = compare_proposals(dict(proposals=pair, comments=[]))["contrasts"]["groups"]
    check.assertEqual([member["field"] for member in group["members"]],
                      ["activities[0].text", "activities[0].criterion",
                       "activities[1].text", "activities[1].criterion"])
    # V0005. El orden puede cambiar, pero intercambiar criterios altera su asociación.
    a, b = [dict(item, objective_index=0) for item in first["activities"]]
    original = dict(first, activities=[a, b])
    reordered = dict(first, activities=[b, a])
    swapped = dict(first, activities=[dict(a, criterion=b["criterion"]), dict(b, criterion=a["criterion"])])
    check.assertEqual([r["status"] for r in rows(original, reordered)[5:]], ["common", "common"])
    changed = rows(original, swapped)
    check.assertEqual([r["status"] for r in changed[5:]], ["common", "different"])
    for _, side in changed[6]["sides"]:
        check.assertEqual(side["shared"], set())


def check_hidden_round(user, drafts):
    """Una ronda aún no publicada en el corte vigente no se abre ni se debate."""
    from unittest.mock import patch
    from django.db import transaction
    from servidor.administracion import proyectos
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.rondas import begin_round, discuss, reveal

    with transaction.atomic():
        with patch.object(proyectos, "begin_round",
                          lambda *a, **kw: begin_round(*a, visible_from=10**9, **kw)):
            hidden = proyectos.activate(user=user, question="¿Qué queda por publicar en la sala?")
        with editing(hidden.pk) as locked:
            pair = [append(locked, hidden.root_id, kind="round.initial", actor_id=actor,
                           reason="Original fuera de corte", data=content).sequence for actor, content in drafts]
        with check.assertRaisesRegex(ValueError, "vigente"):
            reveal(hidden.pk, hidden.root_id, actor_id="coordinador", reason="Fuera de corte")
        with check.assertRaisesRegex(ValueError, "vigente"):
            discuss(hidden.pk, hidden.root_id, actor_id="Brisa", target=pair[1], action="ampliar",
                    comment="Fuera de corte", evidence="Sin publicar")
        check.assertFalse(timeline(hidden.pk).filter(kind__in=("round.reveal", "round.comment")).exists())
        transaction.set_rollback(True)


def simulated_revision(user):
    """La hija hereda sus objetivos al nacer. Una reformulación usa el texto nuevo."""
    from uuid import uuid4
    from django.db import transaction
    from pruebas.structure_case import child, debate
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version
    from servidor.investigacion.rondas import propose, simulate_discussion, simulate_proposals, simulate_reveal

    project = activate(user=user, question="¿Cuánto cuesta el alquiler?")
    key = project.pk
    agreement, *_ = debate(project, project.root_id, "Comparar modalidades de alquiler")
    branch = child("P8", "¿Cuánto dura un turno?", "Convertir turnos en horas")
    branch.update(general_objective="Delimitar el horario facturable",
                  specific_objectives=["Precisar la hora inicial", "Descontar las pausas"])
    other = child("P9", "¿Qué tarifa se aplica?", "Localizar el tarifario")
    split = decide(key, project.root_id, **agreement, children=[branch, other])
    old = split.data["children"][0]["event_id"]
    with check.assertRaises(ValueError):
        simulate_proposals(key, project.root_id, version=project.root.version)
    numbers = simulate_proposals(key, old, version=1)
    records = timeline(key)
    first = list(records.filter(event_id=old, kind="round.initial"))
    check.assertEqual(len(first), 2)
    check.assertEqual(tuple(row.sequence for row in first), numbers)
    for row in first:
        check.assertIn(branch["general_objective"], row.data["general_objective"])
        for objective in branch["specific_objectives"]:
            check.assertIn(objective, row.data["specific_objectives"])
        check.assertNotIn(other["general_objective"], str(row.data))
        check.assertIn(branch["closure_criteria"][0], " ".join(row.data["sources"]))

    new = record_version(project_id=key, question_id=branch["question_id"], version=2,
                         event_id=uuid4().hex, text="¿Cuánto dura un turno nocturno?",
                         author_id="Sol", origin="Ensayo", reason="Acotar el horario",
                         rule_id=split.rule_id, rule_version=split.rule_version)
    with check.assertRaises(ValueError):
        simulate_proposals(key, new.pk, version=2)
    free = dict(general_objective="Registrar descuentos", specific_objectives=["Comparar turnos"],
                assumptions=[], sources=[])
    with check.assertRaises(ValueError):
        propose(key, new.pk, actor_id="Brisa", proposal=free)
    revision = reopen(key, user=user, previous_event=old, event_id=new.pk, reason="Turno nocturno")
    for event in (old, project.root_id):
        with check.assertRaises(ValueError):
            propose(key, event, actor_id="Brisa", proposal=free)
    with check.assertRaises(ValueError):
        simulate_proposals(key, old, version=1)
    with check.assertRaises(ValueError):
        simulate_reveal(key, old, version=1)
    check.assertEqual(records.last(), revision)
    # Aislar el depósito ordinario para conservar intacto el recorrido simulado.
    with transaction.atomic():
        fresh = propose(key, new.pk, actor_id="Brisa", proposal=free)
        check.assertEqual((fresh.event_id, fresh.actor_id, fresh.data), (new.pk, "Brisa", free))
        transaction.set_rollback(True)
    current = simulate_proposals(key, new.pk, version=2)
    check.assertEqual(list(records.filter(event_id=old, kind="round.initial")), first)
    second = list(records.filter(event_id=new.pk, kind="round.initial"))
    check.assertEqual(len(second), 2)
    check.assertEqual(tuple(row.sequence for row in second), current)
    for row in second:
        check.assertIn(new.text, row.data["general_objective"])
        check.assertIn("P8 v2", " ".join(row.data["sources"]))
        check.assertNotIn(branch["general_objective"], str(row.data))
        check.assertFalse(set(branch["specific_objectives"]).intersection(row.data["specific_objectives"]))
    opening = simulate_reveal(key, new.pk, version=2)
    check.assertEqual(opening.data["sequences"], list(current))
    check.assertFalse(records.filter(event_id=old, kind="round.reveal").exists())
    for event, version in ((old, 1), (new.pk, 1)):
        with check.assertRaises(ValueError):
            simulate_discussion(key, event, version=version)
    turns = simulate_discussion(key, new.pk, version=new.version)
    check.assertFalse(records.filter(event_id=old, kind="round.comment").exists())
    check.assertEqual([r.data["target"] for r in records.filter(event_id=new.pk, sequence__in=turns)],
                      [current[0], current[1], current[1]])


def simulated_discussion(user):
    """La división conserva el disenso, sus autores y las citas tras reconectar."""
    from unittest.mock import patch
    from django.core.exceptions import PermissionDenied
    from pruebas.structure_case import child
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import decide
    from servidor.investigacion.rondas import (
        compare_proposals, public_round, simulate_discussion, simulate_proposals, simulate_reveal,
    )

    project = activate(user=user, question="¿Cómo comparar el coste de usar los equipos de dos salas?")
    args = project.pk, project.root_id
    version = project.root.version
    records = timeline(project.pk, event_id=project.root_id)
    method, resources = simulate_proposals(*args, version=version)
    with check.assertRaises(ValueError):
        simulate_discussion(*args, version=version)
    check.assertEqual(records.last().sequence, resources)
    opening = simulate_reveal(*args, version=version)
    other = activate(user=user, question=project.root.text)
    with check.assertRaises(ValueError):
        simulate_discussion(other.pk, project.root_id, version=version)
    with check.assertRaises(ValueError):
        simulate_discussion(*args, version=True)
    check.assertEqual(timeline(other.pk).get().kind, "round.start")
    opened = public_round(*args, with_milestones=True)
    first, second = opened["proposals"]
    common, repeat = first["proposal"]["branches"]
    shared, equipment = second["proposal"]["branches"]
    check.assertEqual(common, shared)
    check.assertNotEqual(repeat["text"], equipment["text"])
    check.assertIn("Subpreguntas", dict(compare_proposals(opened)["summary"])["Coincidencias parciales"])

    with patch("servidor.administracion.moderacion.channel_restricted", side_effect=[False, False, True]):
        with check.assertRaises(PermissionDenied):
            simulate_discussion(*args, version=version)
    check.assertEqual(records.last(), opening)
    numbers = simulate_discussion(*args, version=version)
    connection.close()
    check.assertEqual(simulate_discussion(*args, version=version), numbers)
    comments = list(records.filter(kind="round.comment"))
    check.assertEqual(tuple(row.sequence for row in comments), numbers)
    check.assertEqual([(r.actor_id, r.data["target"], r.data["action"]) for r in comments], [
        (second["actor"], method, "ampliar"), ("Vega (simulada)", resources, "ampliar"),
        (first["actor"], resources, "refutar"),
    ])
    check.assertEqual(public_round(*args, until=opening.sequence, with_milestones=True), opened)
    for index, (row, branch) in enumerate(zip(comments, (common, equipment, repeat), strict=True), 1):
        check.assertIn(branch["text"], row.reason)
        check.assertIn(f"de ensayo E{index}", row.data["evidence"])
        at_comment = public_round(*args, until=row.sequence)
        check.assertEqual([c["sequence"] for c in at_comment["comments"]], list(numbers[:index]))
    objection = comments[-1]
    before = public_round(*args, with_milestones=True)
    check.assertNotIn("decision", before)
    check.assertEqual(before["comments"][-1]["objection_status"]["state"], "pendiente")
    split = decide(*args, actor_id="equipo", selected=resources, scope="Salas A y B de ensayo",
                   reason="La disponibilidad de equipos limita los turnos que podemos comparar.",
                   closure_criteria=["Contrastar las observaciones y los turnos disponibles"],
                   dissent=[objection.reason], children=[
                       child("P2", shared["text"], shared["contribution"]),
                       child("P3", equipment["text"], equipment["contribution"]),
                   ])
    check.assertEqual(split.data["alternatives"], [method])
    check.assertEqual(split.data["discussion"], list(numbers))
    connection.close()
    with check.assertRaises(ValueError):
        simulate_discussion(*args, version=version)
    check.assertEqual(records.last(), split)
    after = public_round(*args, with_milestones=True)
    check.assertEqual(after["decision"]["selected"], resources)
    check.assertEqual(after["decision"]["dissent"], [objection.reason])
    check.assertEqual(after["proposals"], opened["proposals"])
    check.assertEqual(after["comments"], before["comments"])
    check.assertEqual(public_round(*args, until=objection.sequence, with_milestones=True), before)
    for locale, pair in (("es", (method, resources)), ("en", (resources, method))):
        response = client().get(f"/p/{project.pk}/", dict(primera=pair[0], segunda=pair[1], corte=split.sequence),
                                HTTP_ACCEPT_LANGUAGE=locale)
        check.assertEqual(response.status_code, 200)
        doc = parse_html(response.content.decode())
        decision, = elements(doc, id=f"decision-{split.sequence}")
        check.assertIn(split.reason, decision)
        check.assertTrue(any(elements(decision, "a", href=f"#propuesta-{resources}")))
        section, = elements(doc, id="comentarios-par")
        check_evidence(section, pair, comments, english=locale == "en")
        for row in comments:
            note, = elements(section, id=f"comentario-{row.sequence}")
            check.assertTrue(any(elements(note, "a", href=f"#propuesta-{row.data['target']}")))
            check.assertIn(row.reason, note)
            check.assertIn(row.data["evidence"], note)
        status, = elements(section, id=f"estado-{objection.sequence}")
        check.assertEqual(dict(status.attributes)["data-estado"], "pendiente")
        check.assertEqual(dict(status.attributes)["data-alcance"], "metodo")
        summary, = elements(doc, id="sintesis-debate")
        check.assertTrue(any(elements(summary, **{"data-grado": "sin_evaluar"})))
        pending, = elements(summary, **{"data-objecion": str(objection.sequence), "data-estado": "pendiente"})
        check.assertIn(objection.actor_id, pending)
        check.assertIn(objection.reason, pending)
        check.assertTrue(any(elements(pending, "a", href=f"#comentario-{objection.sequence}")))
        check.assertTrue(any(elements(pending, "a", href=f"#propuesta-{resources}")))


def check_decision_reading():
    """El panel y la comparación distinguen propuestas con la misma subpregunta."""
    from django.contrib.auth import get_user_model
    from servidor import portal
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import discuss, propose, reveal

    users = get_user_model().objects
    admin = users.create_user(username="gestora", is_superuser=True)
    reader = users.create_user(username="lector")
    project = activate(user=admin, question="¿Qué coste tiene abrir una sala por la tarde?")
    args = project.pk, project.root_id
    records = timeline(project.pk)
    panel = f"/gestion/p/{project.pk}/"

    def status(browser):
        return browser.post(panel, dict(action="status", data=dict(event_id=project.root_id)),
                            content_type="application/json",
                            HTTP_X_CSRFTOKEN=browser.cookies[portal.CSRF_COOKIE_NAME].value)

    manager, visitor = client(), client()
    for browser, account in ((manager, admin), (visitor, reader)):
        browser.force_login(account)
        browser.get("/entrar/")
    shared = dict(general_objective="Medir el coste por turno",
                  branches=[dict(text="¿Cuánto dura la sesión?", contribution="Estimar las horas de uso")])
    left = propose(*args, actor_id="Sol", proposal=dict(shared, specific_objectives=["Medir horas reservadas"],
                   assumptions=["Turnos completos"], sources=["Agenda de reservas"]))
    right = propose(*args, actor_id="Luz", proposal=dict(shared, specific_objectives=["Medir horas ocupadas"],
                    assumptions=["Pausas sin cobro"], sources=["Registro de asistencia"]))
    check.assertEqual(status(manager).json()["debate"]["proposals"], [])
    opening = reveal(*args, actor_id="equipo", reason="Dos originales independientes")
    note = discuss(*args, actor_id="Sol", target=right.sequence, action="ampliar",
                   comment="Coincidimos en medir el uso", evidence="Registro del martes")
    objection = discuss(*args, actor_id="Luz", target=left.sequence, action="refutar", scope="metodo",
                        comment="Una reserva no garantiza asistencia", evidence="Dos ausencias en el registro")
    before = list(records.values())
    check.assertEqual(status(visitor).status_code, 403)
    debate = status(manager).json()["debate"]
    check.assertEqual(debate["proposals"], [dict(sequence=r.sequence, proposal=r.data) for r in (left, right)])
    check.assertEqual([(c["target"], c["action"], c["evidence"]) for c in debate["comments"]],
                      [(right.sequence, "ampliar", note.data["evidence"]),
                       (left.sequence, "refutar", objection.data["evidence"])])
    check.assertIsNone(debate["decision"])
    for cut, comments in ((objection.sequence, [note, objection]), (opening.sequence, [])):
        page = manager.get(debate["url"] + f"&corte={cut}")
        check.assertEqual(page.status_code, 200)
        doc = parse_html(page.content.decode())
        comparison = check_pair(doc, left.sequence, right.sequence)
        check_fields(comparison, left, right, ["common", "different", "common", "different", "different"])
        if comments:
            section, = elements(doc, id="comentarios-par")
            check_evidence(section, (left.sequence, right.sequence), comments)
            summary, = elements(doc, id="sintesis-debate")
            check.assertTrue(any(elements(summary, **{"data-grado": "sin_evaluar"})))
        else:
            for row in (note, objection):
                check.assertNotIn(row.data["evidence"], page.content.decode())
    check.assertEqual(list(records.values()), before)


def compare_three(project):
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import compare_proposals, discuss, public_round, reveal

    args = project.pk, project.root_id
    url = f"/p/{project.pk}/"
    rows = three_proposals(project)
    ids = [r.sequence for r in rows]
    a, b, c = ids
    tokens = proposal_tokens((row.actor_id, row.data) for row in rows)
    reserved(project, 3, tokens)
    opening = reveal(*args, actor_id="equipo", reason="Tres perspectivas disponibles")
    check.assertEqual(opening.data["sequences"], ids)
    extension = discuss(*args, actor_id="Vega", target=b, action="ampliar",
                        comment="Incluir el periodo", evidence="Boletín mensual")
    objection = discuss(*args, actor_id="Iris", target=a, action="refutar", scope="metodo", language="es",
                        comment="La duración varía", evidence="Anexo de horarios")
    correction = discuss(*args, actor_id="Lira", target=c, action="corregir",
                         comment="Descontar las pausas", evidence="Acta <ficticia> & registro")
    before = timeline(project.pk).count()
    discussion = (extension, objection, correction)
    later = [value for row in discussion for value in (row.reason, row.data["evidence"])]
    reserved(project, 3, tokens + [opening.reason, *later], opening.sequence - 1)
    opened = public_round(*args, until=opening.sequence)
    check.assertEqual([r["proposal"] for r in opened["proposals"]], [r.data for r in rows])
    check.assertEqual(opened["comments"], [])
    check.assertNotIn("opening", opened)  # El contrato de recálculo no recibe los hitos de la ficha.
    # Los estados esperados son simétricos. El orden de los originales sigue la selección.
    expected = {
        (a, b): ["different", "partial", "partial", "common", "common"],
        (a, c): ["different", "different", "different", "missing", "missing"],
        (b, c): ["different", "different", "different", "missing", "missing"],
    }
    shared = dict(compare_proposals(opened)["summary"])
    check.assertEqual(shared, {
        "Coincidencias completas": ["Supuestos", "Fuentes"],
        "Coincidencias parciales": ["Objetivos específicos", "Subpreguntas"],
        "Textos distintos": ["Objetivo general"], "Faltan datos para comparar": [],
    })
    # Mayúsculas distintas y la misma pregunta con otro aporte.
    different = dict(compare_proposals(opened, (str(a), str(c)))["summary"])
    check.assertEqual(different, {
        "Coincidencias completas": [], "Coincidencias parciales": [],
        "Textos distintos": ["Objetivo general", "Objetivos específicos", "Subpreguntas"],
        "Faltan datos para comparar": ["Supuestos", "Fuentes"],
    })
    for (left, right), states in expected.items():
        pair = compare_proposals(opened, (str(left), str(right)))
        reverse = compare_proposals(opened, (str(right), str(left)))
        check.assertEqual([r["status"] for r in pair["rows"]], states)
        check.assertEqual(reverse["summary"], pair["summary"])
        check.assertEqual(reverse["pair"], pair["pair"][::-1])
    # En el corte de apertura aún no hay comentarios ni, por tanto, evidencias.
    for group in compare_proposals(opened)["evidence"]:
        check.assertEqual((group["against"], group["accepted"], group["changes"]), ([], [], []))
    check.assertEqual(public_round(*args, until=opening.sequence), opened)

    def read(browser, **options):
        response = browser.get(url, options)
        check.assertEqual(response.status_code, 200)
        return parse_html(response.content.decode())

    early = read(client(), corte=opening.sequence, vista="red")
    check_pair(early, a, b)
    initial, = elements(early, id="sintesis-debate")
    check.assertIn("Comparar las propuestas y decidir", initial)
    check.assertIn("Sin acuerdos registrados.", initial)
    for row in rows:
        activity, = elements(early, id=f"actividad-{row.sequence}")
        check.assertTrue(any(elements(activity, "time", datetime=opening.occurred_at.isoformat())))
        check.assertIn(row.data["general_objective"], early)
    for text in later:
        check.assertNotIn(text, early)
    middle = read(client(), corte=extension.sequence, primera=b, segunda=c)
    check.assertIn(extension.reason, middle)
    check.assertNotIn(objection.reason, middle)
    check.assertNotIn(correction.reason, middle)
    originals = {row.sequence: row for row in rows}
    for left, right in permutations(ids, 2):
        browser = client()
        params = dict(primera=left, segunda=right, vista="red", pregunta="P1", buscar="horarios",
                      desde=opening.sequence, corte=correction.sequence)
        doc = read(browser, **params)
        panel = check_pair(doc, left, right)
        states = expected[tuple(sorted((left, right)))]
        check_fields(panel, originals[left], originals[right], states)
        check.assertIn("Debate sobre cómo investigar esta pregunta", doc)
        check.assertIn("Una coincidencia de texto no implica un acuerdo", panel)
        check.assertIn("no consta una decisión", doc)
        check.assertEqual(str(panel).count("Misma pregunta, distinto aporte"), 2 if c in (left, right) else 0)
        check.assertEqual(str(panel).count("En ambas"), 10 if c not in (left, right) else 0)
        intro, = elements(doc, **{"class": "round-intro"})
        joint, = elements(intro, "a")
        link = urlsplit(dict(joint.attributes)["href"])
        check.assertEqual(link.fragment, "cronologia")
        publication = read(browser, **parse_qs(link.query))
        check_pair(publication, left, right)
        check.assertEqual(len(list(elements(publication, **{"class": "event-proposal"}))), 3)
        for text in later:
            check.assertNotIn(text, publication)
        remaining, = set(ids) - {left, right}
        change_pair(browser, url, panel, params, ids, (right, remaining))
        comments, = elements(doc, id="comentarios-par")
        check_evidence(comments, (left, right), discussion)
        for row in discussion:
            comment, = elements(doc, id=f"comentario-{row.sequence}")
            target = row.data["target"]
            check.assertEqual(row.reason in comments, target in (left, right))
            check.assertTrue(any(elements(comment, "a", href=f"#propuesta-{target}")))
            check.assertTrue(any(elements(doc, "a", href=f"#comentario-{row.sequence}")))
            original, = elements(doc, id=f"propuesta-{target}")
            check.assertTrue(any(elements(doc, "a", href=f"#propuesta-{target}")))
            check.assertIn(row.actor_id, comment)
            evidence, = elements(comment, "span", lang=row.data.get("language", "und"))
            check.assertEqual(evidence.children, [row.data["evidence"]])
            activity, = elements(doc, id=f"actividad-{row.sequence}")
            check.assertTrue(any(elements(activity, "time", datetime=row.occurred_at.isoformat())))
            check.assertTrue(any(elements(activity, "a", href=f"#comentario-{row.sequence}")))
            check.assertTrue(any(elements(activity, "a", href=f"#propuesta-{target}")))
        check.assertIn("Vega propone ampliar la propuesta de Lira.", doc)
        check.assertIn("Iris cuestiona la propuesta de Vega.", doc)
        check.assertIn("Lira propone corregir la propuesta de Iris.", doc)
        check.assertFalse(any(elements(doc, "ficticia")))
        check.assertEqual("No se registraron objeciones" in comments, a not in (left, right))
        check.assertEqual("Pendiente de respuesta" in comments, a in (left, right))
        synthesis, = elements(doc, id="sintesis-debate")
        method, = elements(synthesis, "section", **{"data-alcance": "metodo"})
        check.assertIn(objection.reason, method)
        for anchor in (f"#propuesta-{a}", f"#comentario-{objection.sequence}"):
            check.assertTrue(any(elements(method, "a", href=anchor)))
        check.assertIn("Sin evaluar", synthesis)
        check.assertIn("Responder a las objeciones pendientes", synthesis)
        check.assertNotIn(correction.reason, synthesis)
        english = switch_pair_to_english(browser, doc, params)
        translated_synthesis, = elements(english, id="sintesis-debate")
        check.assertIn("Respond to outstanding objections with evidence.", translated_synthesis)
        check.assertIn("Not assessed", translated_synthesis)
        if (left, right) == (a, c):
            # El selector envía el fragmento de la síntesis junto con la consulta de este corte.
            returned = parse_html(switch_language(browser, english, "es", fragment="sintesis-debate"))
            check_pair(returned, a, c)
            check.assertEqual(language_destination(returned), language_destination(doc))
            for page, grade, pending in ((english, "Not assessed", "Awaiting a reply"),
                                         (returned, "Sin evaluar", "Pendiente de respuesta")):
                summary, = elements(page, "section", id="sintesis-debate", tabindex="-1")
                block, = elements(summary, **{"data-grado": "sin_evaluar"})
                label, = elements(block, "span", **{"class": "convergence-label"})
                check.assertEqual(label.children, [grade])
                entry, = elements(summary, **{"data-objecion": str(objection.sequence)})
                detail, = elements(page, id=f"estado-{objection.sequence}")
                for region in (entry, detail):
                    state, = elements(region, **{"class": "objection-state"})
                    check.assertEqual(state.children, [pending])
        translated = check_pair(english, left, right)
        check_fields(translated, originals[left], originals[right], states, english=True)
        translated_comments, = elements(english, id="comentarios-par")
        check_evidence(translated_comments, (left, right), discussion, english=True)
        for label in ("Compare proposals", "Overall objective", "Specific objectives", "Subquestions",
                      "Assumptions", "Sources", "Different wording"):
            check.assertIn(label, translated)
        check.assertEqual("Full matches" in translated, c not in (left, right))
        check.assertEqual("Partial matches" in translated, c not in (left, right))
        check.assertEqual("Missing data for comparison" in translated, c in (left, right))
        check.assertEqual("Same question, different contribution" in translated, c in (left, right))
        check.assertIn("P1 · v1", english)
        for row in rows:
            original, = elements(english, id=f"propuesta-{row.sequence}")
            texts = [v.children for v in elements(original, "span", lang="und")]
            check.assertIn([row.data["general_objective"]], texts)
        check.assertIn("Vega suggests expanding Lira’s proposal.", english)
        check.assertIn("Boletín mensual", english)
    for bad in (dict(primera=b, segunda=b), dict(primera=c), dict(primera=[a, b], segunda=c),
                dict(primera=opening.sequence, segunda=c), dict(primera="fuera-del-corte", segunda=b)):
        doc = read(client(), **bad)
        panel = check_pair(doc, a, b)
        check.assertIn("Elige dos propuestas distintas", panel)
        alert, = elements(panel, id="error-par", role="alert")
        check.assertEqual(len(list(elements(panel, "select", **{"aria-describedby": "error-par"}))), 2)
        check.assertNotIn("fuera-del-corte", str(doc))
        check.assertNotIn("primera", language_destination(doc))
    invalid = parse_html(client().get(url, dict(primera=c, segunda=c), HTTP_ACCEPT_LANGUAGE="en").content.decode())
    notice, = elements(check_pair(invalid, a, b), id="error-par", role="alert")
    check.assertIn("Choose two different proposals from this round. The first two are shown.", notice)
    check.assertEqual(timeline(project.pk).count(), before)
    check_unrelated_events(project, extension, correction)
    accepted_correction(project, ids, discussion)
    check.assertEqual(timeline(project.pk).count(), before)
    decision_outside_pair(project, ids, correction.sequence)
    print("3 propuestas · 3 pares en ambos órdenes · 3 comentarios · 2 idiomas")


CONVERGENCE_LABELS = {
    "sin_evaluar": {"es": "Sin evaluar", "en": "Not assessed"},
    "parcial": {"es": "Convergencia parcial", "en": "Partial convergence"},
    "alta": {"es": "Convergencia confirmada", "en": "Confirmed convergence"},
    "baja": {"es": "Convergencia cuestionada", "en": "Challenged convergence"},
}


def convergence_example(user):
    """Registrar los cuatro grados con el dictamen independiente de P30."""
    from pruebas.cierre_case import exercise as first_verdict
    from pruebas.replica_case import join
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.objeciones import record_synthesis

    project, events, verdict = first_verdict(admin=user, confirmed_only=True)
    args = project.pk, events["P30"]
    editor, _ = join(*args, "Faro")
    cuts = {}
    previous = None
    for grade, grounds in (
        ("sin_evaluar", None),
        ("parcial", "Las propuestas coinciden en el precio para cuatro horas."),
        ("alta", "Ambas propuestas reproducen la tarifa del turno completo."),
        ("baja", "Las propuestas discrepan sobre el coste de usar solo dos horas."),
    ):
        previous = record_synthesis(
            *args, session=editor, request_id=grade, authorize=lambda *_: True, previous=previous,
            convergence=grade, grounds=grounds, verdict=verdict if grounds else None, language="es",
            evidence=["E124 y tabla V4."], next_step="Comparar calendarios.")
        cuts[grade] = previous
    rows = timeline(project.pk, event_id=events["P30"]).filter(kind="debate.synthesis")
    check.assertEqual({row.data["convergence"]: row.sequence for row in rows}, cuts)
    check.assertEqual(cuts.keys(), CONVERGENCE_LABELS.keys())
    return project, events["P30"], cuts


def unsupported_grades(user, project, event, cuts):
    """Releer síntesis heredadas sin uno de sus respaldos y reabrir P30."""
    from uuid import uuid4
    from pruebas.replica_case import join
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import reopen
    from servidor.investigacion.history import record_version
    from servidor.investigacion.objeciones import record_synthesis
    from servidor.investigacion.rondas import simulate_proposals, simulate_reveal

    key = project.pk
    rows = timeline(key, event_id=event)
    pair = rows.get(kind="round.reveal").data["sequences"]
    original = rows.get(sequence=cuts["alta"])
    author = original.actor_id
    signer = rows.get(sequence=original.data["verdict"]).actor_id
    values = {k: original.data[k] for k in ("language", "convergence", "grounds", "evidence", "verdict")}

    def legacy(target, actor, label, previous, error, **change):
        session, joined = join(key, target, actor)
        with check.assertRaisesRegex(ValueError, error):
            record_synthesis(key, target, session=session, request_id=label, previous=previous,
                             next_step=original.reason, authorize=lambda *_: True, **(values | change))
        # Solo el ensayo inserta datos históricos incompletos. La síntesis original sigue intacta.
        data = dict(original.data, request_id=label, previous=previous, join_sequence=joined["sequence"],
                    alias=joined["author"]["alias"], **change)
        with editing(key) as locked:
            return append(locked, target, actor_id=actor, kind=original.kind, reason=original.reason, data=data).sequence

    previous = cuts["baja"]
    cases = []
    for label, actor, error, change in (
        ("Sin dictamen", author, "Referencia de debate inválida", dict(verdict=None)),
        ("Dictamen propio", signer, "dictamen independiente vigente", {}),
        ("Evidencia retirada", author, "Falta la evidencia determinante", dict(evidence=[])),
    ):
        previous = legacy(event, actor, label, previous, error, **change)
        cases.append((label, pair, previous))

    new = record_version(project_id=key, event_id=uuid4().hex, question_id="P30", version=2,
                         text="¿Cuánto cuesta un turno nocturno?", author_id="Sol", origin="Ensayo",
                         reason="Acotar el horario", rule_id=original.rule_id, rule_version=original.rule_version)
    reopen(key, user=user, previous_event=event, event_id=new.pk, reason=new.reason)
    current = simulate_proposals(key, new.pk, version=2)
    opening = simulate_reveal(key, new.pk, version=2)
    cases.append(("Nueva versión", current, opening.sequence))
    legacy(new.pk, author, "Reutilizar dictamen", None, "dictamen independiente vigente")
    cases.append(("Dictamen de otra versión", current, None))
    return cases


def check_convergence(user):
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import public_round

    project, event, cuts = convergence_example(user)
    unsupported = unsupported_grades(user, project, event, cuts)
    for grade, cut in cuts.items():
        browser = client()
        params = dict(pregunta="P30", vista="arbol", corte=cut)
        spanish = parse_html(browser.get(f"/p/{project.pk}/", params).content.decode())
        english = switch_pair_to_english(browser, spanish, params)
        for lang, page in (("es", spanish), ("en", english)):
            summary, = elements(page, id="sintesis-debate")
            panel, = elements(summary, **{"class": "convergence"})
            check.assertEqual(dict(panel.attributes)["data-grado"], grade)
            label, = elements(panel, **{"class": "convergence-label"})
            check.assertEqual(label.children, [CONVERGENCE_LABELS[grade][lang]])
            warning, = elements(page, id="aviso-acuerdo")
            check.assertEqual("hidden" in dict(warning.attributes), grade != "sin_evaluar")

    for label, pair, cut in unsupported:
        stored = timeline(project.pk, until=cut).select_related("event").last()
        debate = public_round(project.pk, stored.event_id, until=cut, with_milestones=True)
        has_record = stored.kind == "debate.synthesis"
        if has_record:
            check.assertEqual(stored.data["convergence"], "alta")
            record = debate["synthesis"]
            check.assertEqual((record["sequence"], record["convergence"], record["needs_review"], record["grounds"]),
                              (stored.sequence, "sin_evaluar", True, None), label)
        else:
            check.assertEqual((stored.kind, stored.event.version), ("round.reveal", 2))
            check.assertNotIn("synthesis", debate)
        browser = client()
        params = dict(pregunta="P30", vista="arbol", primera=pair[1], segunda=pair[0])
        if cut:
            params["corte"] = cut
        spanish = parse_html(browser.get(f"/p/{project.pk}/", params).content.decode())
        english = switch_pair_to_english(browser, spanish, params)
        for lang, page in (("es", spanish), ("en", english)):
            check_pair(page, pair[1], pair[0])
            title, = elements(page, id="titulo-debate")
            check.assertIn(f"P30 · v{stored.event.version}", title)
            summary, = elements(page, id="sintesis-debate")
            panel, = elements(summary, **{"class": "convergence"})
            check.assertEqual(dict(panel.attributes)["data-grado"], "sin_evaluar", label)
            heading, = elements(panel, **{"class": "convergence-label"})
            check.assertEqual(heading.children, [CONVERGENCE_LABELS["sin_evaluar"][lang]])
            check.assertEqual(("Falta respaldo vigente" if lang == "es" else "lacks current support") in panel,
                              has_record)
            check.assertNotIn("Ambas propuestas reproducen", panel)
            check.assertEqual("E124 y tabla V4." in summary, bool(stored.data.get("evidence")))
        if cut is None:
            updates = browser.get(f"/p/{project.pk}/canal/P30/2/", {"despues": debate["opening"]["sequence"]})
            check.assertEqual(updates.status_code, 200)
            live, = elements(parse_html(updates.content.decode()), **{"class": "convergence"})
            check.assertEqual(live, panel)


def long_dissent():
    """Combinar un disenso breve, una referencia sin espacios y un párrafo extenso."""
    return ["Falta el uso efectivo", "Referencia <pendiente> & " + "D" * 2000,
            "La tarifa cambia con las horas de uso. " * 30 + "Falta comprobar el último turno."]


def decision_outside_pair(project, ids, before):
    from pruebas.structure_case import child
    from servidor.administracion.proyectos import INITIAL_CRITERIA
    from servidor.investigacion.estructura import decide

    a, b, c = ids
    daughter = child("P20", "¿Cuánto dura un turno?", "Convertir turnos a horas")
    # Es una cita original aunque coincida literalmente con una etiqueta del portal.
    daughter["closure_criteria"] = [INITIAL_CRITERIA]
    decision = decide(project.pk, project.root_id, actor_id="equipo", selected=b,
                      scope="Sala de ensayo", closure_criteria=["Citar tarifas fechadas"],
                      reason="Separar la duración y los descuentos", dissent=long_dissent(),
                      children=[daughter, child("P21", "¿Hay descuentos?", "Calcular el ahorro")])
    url = f"/p/{project.pk}/"
    browser = client()

    def visit(**params):
        response = browser.get(url, params, HTTP_ACCEPT_LANGUAGE="en")
        check.assertEqual(response.status_code, 200)
        return parse_html(response.content.decode())

    params = dict(vista="red", pregunta="P1", primera=c, segunda=a)
    check.assertNotIn(decision.reason, visit(**params, corte=before))
    doc = visit(**params, corte=decision.sequence)
    check_pair(doc, c, a)
    check.assertIn("outside the selected pair", doc)
    check.assertIn("Scientific agreement has not been assessed.", doc)
    check.assertIn("Field by field", doc)
    check.assertIn("Recorded decision and dissent", doc)
    check.assertIn("Propose an overall objective", doc)
    check.assertIn(decision.reason, doc)
    choice, = elements(doc, **{"class": "round-decision"})
    check.assertTrue(any(elements(choice, "a", href=f"#propuesta-{b}")))
    others, = elements(doc, "details", **{"class": "other-proposals"})
    check.assertTrue(any(elements(others, id=f"propuesta-{b}")))
    modes, = elements(doc, **{"class": "modes"})
    links = list(elements(modes, "a"))
    check.assertEqual(len(links), 4)
    links.append(next(elements(doc, "a", **{"class": "bond"})))
    for link in links:
        query = parse_qs(urlsplit(dict(link.attributes)["href"]).query)
        check.assertEqual(query["corte"], [str(decision.sequence)])
        check_pair(visit(**query), c, a)
    spanish = parse_html(client().get(url, dict(params, corte=decision.sequence),
                                      HTTP_ACCEPT_LANGUAGE="es").content.decode())
    section, = elements(spanish, **{"class": "round-decision"})
    record, = elements(section, "dl", **{"class": "decision-record"})
    check.assertTrue(any(elements(record, "a", href=f"#propuesta-{b}")))
    check.assertIn(decision.reason, record)
    for page, language in ((doc, "en"), (spanish, "es")):
        summary, = elements(page, id="sintesis-debate")
        check.assertIn("Dissent recorded in decision" if language == "en" else "Disensos de la decisión", summary)
        check.assertIn(long_dissent()[0], summary)
        check.assertNotIn("D" * 2000, summary)
        check.assertFalse(any(elements(summary, "pendiente")))
        check.assertTrue(any(elements(page, id=f"decision-{decision.sequence}")))
        check.assertEqual(len(list(elements(summary, "a", href=f"#decision-{decision.sequence}"))), 2)
        cards, = elements(summary, **{"class": "debate-elements"})
        for number in ids:
            card, = elements(cards, **{"data-propuesta": str(number)})
            for value in ("Comparar los proveedores", "Comprobar la vigencia de cada oferta", "Un turno de dos horas"):
                check.assertEqual(value in card, number == b)
            for excluded in ("Tarifario anual", "¿Hay descuentos por volumen?", "Convertir turnos a horas"):
                check.assertNotIn(excluded, card)
    check_live_summary(project, before, decision.sequence, f"decision-{decision.sequence}")
    for language_section in (choice, section):
        details, = elements(language_section, "dl", **{"class": "decision-record"})
        check.assertEqual([li.children for li in elements(details, "li")], [[s] for s in long_dissent()])
    check.assertNotIn("no indica que hubiera consenso", record)
    check.assertIn("no indica si se combinarán los enfoques", record)
    check.assertNotIn("Se acordó", section)
    earlier = parse_html(client().get(url, dict(params, corte=before), HTTP_ACCEPT_LANGUAGE="es").content.decode())
    check.assertFalse(any(elements(earlier, "dl", **{"class": "decision-record"})))
    check.assertIn("no consta una decisión", earlier)
    for text in long_dissent():
        check.assertNotIn(text, earlier)
    period, = elements(doc, "form", **{"class": "period"})
    controls = [(dict(i.attributes)["name"], dict(i.attributes)["value"]) for i in elements(period, "input")]
    check_pair(visit(**parse_qs(urlencode(controls)), desde=before), c, a)
    other = visit(pregunta="P20", primera=c, segunda=a, corte=decision.sequence)
    debate, = elements(other, id="debate")
    check.assertIn(daughter["contribution"], debate)
    check.assertIn(INITIAL_CRITERIA, debate)
    check.assertNotIn("Propose an overall objective", debate)
    check.assertNotIn("primera", language_destination(other))
    check.assertFalse(any(elements(other, id="comparar")))


def stalled_debate(project, user, start, opening, first, second):
    """Pausar y reanudar un debate abierto sin perder originales ni decidir por plazo."""
    from django.db import transaction
    from pruebas.panel_case import pause
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import discuss, propose, public_round, reveal, review_due_rounds

    args = project.pk, project.root_id
    records = timeline(project.pk)
    debate = public_round(*args, with_milestones=True)
    due = opening.occurred_at + timedelta(hours=start.data["review_hours"])
    pause(project, user, "pause")
    paused = list(records.values())
    review_due_rounds(now=due)
    check.assertEqual(list(records.values()), paused)
    pause(project, user, "resume")
    saved = list(records.values())
    review_due_rounds(now=due - timedelta(microseconds=1))
    check.assertEqual(list(records.values()), saved)
    review_due_rounds(now=due)
    review = records.get(kind="round.review", data__reference=opening.sequence)
    check.assertEqual(review.actor_id, "sistema")
    check.assertEqual(review.data["cause"], "debate_sin_avance")
    check.assertEqual(review.data["last_event"], dict(sequence=opening.sequence, kind="round.reveal",
                                                      occurred_at=opening.occurred_at.isoformat()))
    check.assertEqual(review.data["review_due_at"], due.isoformat())
    check.assertNotIn("selected", review.data)
    connection.close()
    check.assertEqual(propose(*args, actor_id=first.actor_id, proposal=first.data), first)
    check.assertEqual(reveal(*args, actor_id="coordinador", reason="Consulta repetida"), opening)
    for moment in (due, due + timedelta(days=2)):
        review_due_rounds(now=moment)
    check.assertEqual(list(records.exclude(pk=review.pk).values()), saved)
    after = public_round(*args, with_milestones=True)
    check.assertEqual(after, dict(debate, diagnosis=review.data))
    check.assertEqual(after["phase"], "Debate abierto")
    check.assertNotIn("decision", after)
    check.assertFalse(records.filter(kind__startswith="tree.").exists())

    # Comprobar que se puede seguir deliberando y conservar el par de la prueba web.
    with transaction.atomic():
        later = discuss(*args, actor_id=first.actor_id, target=second.sequence, action="ampliar",
                        comment="Comparar con el turno de tarde", evidence="Bitácora de ensayo")
        review_due_rounds(now=due + timedelta(days=3))
        check.assertEqual(public_round(*args)["comments"][-1]["sequence"], later.sequence)
        check.assertEqual(records.filter(kind="round.review", data__reference=opening.sequence).count(), 1)
        transaction.set_rollback(True)
    return review


def exercise():
    from django.core.exceptions import PermissionDenied
    from django.db import transaction
    from servidor.administracion.proyectos import activate
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.rondas import discuss, propose, public_round, reveal, review_due_rounds, review_progress

    user = sample_admin()
    project = activate(user=user, question="¿Qué incluye la tarifa?", context="Sala 17")
    args = (project.pk, project.root_id)
    url = f"/p/{project.pk}/"

    def web():
        return client().get(url).content.decode()

    records = timeline(project.pk)
    start = records.get()
    check.assertEqual(start.kind, "round.start")
    template = project.settings_snapshot["template"]
    check.assertEqual((start.rule_id, start.rule_version), (template["id"], template["version"]))
    check.assertEqual(project.root.version, 1)
    check.assertEqual(start.data["background"], "Sala 17")
    check.assertIsNone(public_round(*args, until=0))
    check.assertEqual(public_round(*args)["count"], 0)
    check.assertIsNone(review_progress(*args, now=start.occurred_at + timedelta(hours=23, minutes=59)))
    review_due_rounds(now=start.occurred_at + timedelta(hours=24))
    review_due_rounds(now=start.occurred_at + timedelta(hours=25))
    check.assertEqual(records.filter(kind="round.review").count(), 1)
    check.assertEqual(public_round(*args)["diagnosis"], dict(
        proposal_count=0, reference=start.sequence, cause="sin_propuestas",
        last_event=dict(sequence=start.sequence, kind="round.start", occurred_at=start.occurred_at.isoformat()),
        review_due_at=(start.occurred_at + timedelta(hours=24)).isoformat(),
        reason="Aún no hay propuestas. Falta identificar qué impide la primera contribución.",
        next_action="Revisar la convocatoria, las competencias disponibles y los recursos autorizados.",
    ))
    check.assertIn("Aún no hay propuestas", web())
    reserved(project, 0, [])

    a = dict(general_objective="Comparar tarifas", specific_objectives=["Separar tasas"],
             assumptions=["Un turno"], sources=["Acta longitudinal"])
    b = dict(general_objective="Desglosar la cotización", specific_objectives=["Evaluar descuentos"],
             assumptions=[], sources=["Boletín externo"])
    for invalid in ("sistema", " Vega"):
        with check.assertRaises(PermissionDenied):
            propose(*args, actor_id=invalid, proposal=a)
    with transaction.atomic():
        # La raíz ya existe pero el corte que la publica todavía no se ha alcanzado.
        from unittest.mock import patch
        from servidor.administracion import proyectos
        from servidor.investigacion.rondas import begin_round
        with patch.object(proyectos, "begin_round", lambda *a, **kw: begin_round(*a, visible_from=2, **kw)):
            hidden = activate(user=user, question="¿Qué queda por publicar?")
        with check.assertRaises(ValueError):
            propose(hidden.pk, hidden.root_id, actor_id="Vega", proposal=b)
        check.assertEqual(timeline(hidden.pk).count(), 1)
        transaction.set_rollback(True)
    first = propose(*args, actor_id="Vega", proposal=a)
    with transaction.atomic():
        from pruebas.panel_case import pause
        pause(project, user, "pause")
        check.assertEqual(propose(*args, actor_id="Vega", proposal=a).pk, first.pk)
        with check.assertRaises(PermissionDenied):
            propose(*args, actor_id="Nara", proposal=b)
        transaction.set_rollback(True)
    connection.close()
    check.assertEqual(propose(*args, actor_id="Vega", proposal=a).pk, first.pk)
    with check.assertRaises(ValueError):
        propose(*args, actor_id="Vega", proposal=b)
    with check.assertRaises(ValueError):
        reveal(*args, actor_id="coordinador", reason="Primera propuesta")
    with check.assertRaises(ValueError):
        discuss(*args, actor_id="Nara", target=first.sequence, action="refutar",
                comment="Aclarar", evidence="Apéndice")
    other = activate(user=user, question="¿Cuáles son los horarios?")
    with check.assertRaises(ValueError):
        propose(other.pk, project.root_id, actor_id="Lira", proposal=b)
    diagnosis = review_progress(*args, now=first.occurred_at + timedelta(hours=24))
    check.assertEqual(review_progress(*args, now=first.occurred_at + timedelta(hours=25)).pk, diagnosis.pk)
    check.assertEqual(diagnosis.data, dict(
        proposal_count=1, reference=first.sequence, cause="una_propuesta",
        last_event=dict(sequence=first.sequence, kind="round.initial", occurred_at=first.occurred_at.isoformat()),
        review_due_at=(first.occurred_at + timedelta(hours=24)).isoformat(),
        reason="Hay una sola propuesta. Falta aclarar qué limita la participación.",
        next_action="Destacar la tarea en el mercado y evaluar si La Horda fundadora puede ayudar.",
    ))
    check.assertEqual(public_round(*args)["diagnosis"], diagnosis.data)
    check.assertEqual(records.filter(kind="round.review").count(), 2)
    check.assertIn("mercado", web())
    tokens = ["Vega", "Comparar tarifas", "Separar tasas", "Un turno", "Acta longitudinal"]
    reserved(project, 1, tokens)
    second = propose(*args, actor_id="Nara", proposal=b)
    check.assertIsNone(public_round(*args)["diagnosis"])
    check.assertEqual(public_round(*args)["count"], 2)
    check.assertEqual(public_round(*args)["proposals"], [])
    tokens.extend(("Nara", "Desglosar la cotización", "Evaluar descuentos", "Boletín externo"))
    reserved(project, 2, tokens)
    opening = reveal(*args, actor_id="coordinador", reason="Dos perspectivas disponibles")
    check.assertEqual(opening.data["sequences"], [first.sequence, second.sequence])
    saved = list(records.values())
    check.assertEqual(propose(*args, actor_id="Vega", proposal=a).pk, first.pk)
    check.assertEqual(propose(*args, actor_id="Nara", proposal=b).pk, second.pk)
    check.assertEqual(reveal(*args, actor_id="coordinador", reason="Reintento").pk, opening.pk)
    check.assertEqual(list(records.values()), saved)
    check.assertEqual(records.get(kind="round.reveal").reason, "Dos perspectivas disponibles")
    check.assertEqual(public_round(*args, until=opening.sequence - 1)["proposals"], [])
    visible = public_round(*args, until=opening.sequence)
    check.assertEqual([v["proposal"] for v in visible["proposals"]], [a, b])
    with check.assertRaises(ValueError):
        propose(*args, actor_id="Iris", proposal=a)
    with check.assertRaises(ValueError):
        discuss(*args, actor_id="Nara", target=start.sequence, action="refutar",
                comment="Aclarar", evidence="Apéndice")
    extension = discuss(*args, actor_id="Nara", target=first.sequence, action="ampliar",
                        comment="Separar costes fijos", evidence="Apéndice")
    # Reabrir por error no desplaza la publicación conjunta ni el plazo de §25.4.
    retry = reveal(*args, actor_id="Vega", reason="Reintento tardío")
    check.assertEqual((retry.pk, retry.actor_id, retry.reason), (opening.pk, opening.actor_id, opening.reason))
    check.assertEqual(records.last().sequence, extension.sequence)
    inactive = stalled_debate(project, user, start, opening, first, second)
    check.assertEqual(inactive.data["reference"], opening.sequence)
    check.assertEqual(review_progress(*args, now=opening.occurred_at + timedelta(hours=25)).pk, inactive.pk)
    check.assertIsNone(public_round(*args, until=extension.sequence)["diagnosis"])
    check.assertEqual(public_round(*args, until=opening.sequence), visible)
    check.assertEqual(records.filter(kind="round.review").count(), 3)
    after, = elements(parse_html(web()), id="sintesis-debate")
    check.assertIn("Sin evaluar", after)
    check.assertNotIn(inactive.reason, after)
    check.assertEqual(public_round(*args, until=opening.sequence)["comments"], [])
    check.assertEqual(public_round(*args)["proposals"][0]["proposal"], a)
    published = web()
    for token in (*tokens, "Separar costes fijos", "Apéndice"):
        check.assertIn(token, published)
    published_doc = parse_html(published)
    panel = check_pair(published_doc, first.sequence, second.sequence)
    states = ["different", "different", "missing", "missing", "different"]
    check_fields(panel, first, second, states)
    section, = elements(published_doc, id="comentarios-par")
    check_evidence(section, (first.sequence, second.sequence), [extension])
    check.assertFalse(any(elements(panel, "select")))
    check.assertIn("Sin declarar", panel)
    check.assertIn("Textos distintos", panel)
    check.assertNotIn("Coincidencias", panel)
    for locale, error in (("es", "El par solicitado no es válido"), ("en", "The requested pair is invalid")):
        for params in (dict(primera="inexistente"), dict(primera=first.sequence, segunda=first.sequence)):
            doc = parse_html(client().get(url, params, HTTP_ACCEPT_LANGUAGE=locale).content.decode())
            panel = check_pair(doc, first.sequence, second.sequence)
            notice, = elements(panel, role="alert", id="error-par")
            check.assertIn(error, notice)
            check.assertFalse(any(elements(panel, "select")))
            check.assertNotIn("primera", language_destination(doc))
            check.assertNotIn("inexistente", str(doc))
    swapped = dict(primera=second.sequence, segunda=first.sequence)
    browser = client()
    doc = parse_html(browser.get(url, swapped).content.decode())
    panel = check_pair(doc, second.sequence, first.sequence)
    check_fields(panel, second, first, states)
    check.assertFalse(any(elements(panel, "select")))
    check.assertFalse(any(elements(panel, role="alert")))
    check.assertEqual(parse_qs(urlsplit(language_destination(doc)).query)["primera"], [str(second.sequence)])
    english = switch_pair_to_english(browser, doc, dict(vista="arbol", pregunta="P1", **swapped))
    check_fields(check_pair(english, second.sequence, first.sequence), second, first, states, english=True)
    reserved(project, 1, tokens, diagnosis.sequence)
    reserved(project, 2, tokens + [opening.reason], opening.sequence - 1)
    with check.assertRaises(IntegrityError):
        records.update(reason="cambio")
    with check.assertRaises(IntegrityError):
        records.filter(pk=first.pk).delete()
    check.assertEqual(list(records.values_list("sequence", flat=True)),
                      list(range(1, records.count() + 1)))
    print("2 propuestas · 1 apertura · 1 ampliación · 3 diagnósticos")
    compare_three(other)
    ordinary_proposals(user)
    activity_round(user)
    contrasted_round(user)
    simulated_projects(user)
    simulated_opening(user)
    simulation_limits(user)
    simulated_revision(user)
    simulated_discussion(user)
    check_convergence(user)
    check_decision_reading()


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
