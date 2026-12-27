"""Comprobaciones compartidas de reserva, comparación y lectura de originales de La Horda."""

from html import escape
import json
from urllib.parse import parse_qs, urlencode, urlsplit

from django.test.html import parse_html

from pruebas.idioma_case import elements, language_destination
from pruebas.portal_case import check, client, submit


def proposal_tokens(drafts):
    tokens = []
    for actor, data in drafts:
        tokens.extend((actor, data["general_objective"], *data["specific_objectives"],
                       *data["assumptions"], *data["sources"]))
        for branch in data.get("branches", ()):
            tokens.extend(branch.values())
        for activity in data.get("activities", ()):
            tokens.extend((activity["text"], activity["criterion"]))
    return tokens


def reserved(project, total, tokens, until=None):
    from servidor.investigacion.rondas import compare_proposals, public_round

    public = public_round(project.pk, project.root_id, until=until, with_milestones=True)
    check.assertEqual((public["count"], public["proposals"], public["comments"]), (total, [], []))
    check.assertEqual(public["phase"], "Propuestas independientes")
    check.assertNotIn("opening", public)
    check.assertNotIn("decision", public)
    check.assertEqual(public["opening_reason"], "")
    check.assertIsNone(compare_proposals(public, ("2", "3")))
    for token in tokens:
        check.assertNotIn(token, json.dumps(public, ensure_ascii=False))
    for view in ("arbol", "mapa", "lista", "red"):
        params = dict(vista=view, primera="2", segunda="3")
        if until:
            params["corte"] = until
        for locale in ("es", "en"):
            response = client().get(f"/p/{project.pk}/", params, HTTP_ACCEPT_LANGUAGE=locale)
            check.assertEqual(response.status_code, 200)
            page = response.content.decode()
            label = "Propuestas iniciales recibidas" if locale == "es" else "Initial proposals received"
            check.assertIn(f"{label} · {total}</strong>", page)
            for token in (*tokens, 'id="propuesta-', 'id="comentario-', 'id="comparar"', '>VS<',
                          'name="primera"', 'name="segunda"', 'primera=', 'segunda=', 'class="agent-mark"',
                          'id="error-par"', 'id="sintesis-debate"', 'class="objection-status"'):
                check.assertNotIn(token, page)
            for token in tokens:
                check.assertNotIn(escape(token), page)
            for token in ('class="field-by-field"', 'class="evidence-summary"', 'class="decision-record"'):
                check.assertNotIn(token, page)
            if total == 1:
                check.assertIn("Hace falta otra propuesta" if locale == "es" else "Another independent proposal", page)
                check.assertIn("Debate sobre cómo investigar esta pregunta" if locale == "es" else
                               "Debate on how to investigate this question", page)
            if diagnosis := public["diagnosis"]:
                if locale == "es":
                    check.assertIn(diagnosis["reason"], page)
                    check.assertIn(diagnosis["next_action"], page)
                elif total == 1:
                    check.assertIn("There is only one proposal.", page)
                    check.assertIn("Highlight the task in the marketplace", page)
                elif total == 0:
                    check.assertIn("There are no proposals yet.", page)
                    check.assertIn("Review the call for contributions", page)
    return public


def three_proposals(project):
    from servidor.investigacion.rondas import propose

    branch = dict(text="¿Cuánto dura un turno?", contribution="Convertir turnos a horas")
    first = dict(general_objective="Calcular el coste por hora", specific_objectives=["Separar las tasas"],
                 assumptions=["Un turno de dos horas"], sources=["Tarifario anual", "Acta de la sede"],
                 branches=[branch])
    second = dict(general_objective="Comparar los proveedores", specific_objectives=["Separar las tasas",
                  "Comprobar la vigencia de cada oferta"], assumptions=["Un turno de dos horas"],
                  sources=["Acta de la sede", "Tarifario anual"], branches=[branch, dict(
                      text="¿Hay descuentos por volumen?", contribution="Estimar el ahorro mensual")])
    third = dict(general_objective="Medir el uso del equipo", specific_objectives=["Separar las Tasas"],
                 assumptions=[], sources=[], branches=[dict(branch, contribution="Medir el tiempo efectivo")])
    return [propose(project.pk, project.root_id, actor_id=actor, proposal=content)
            for actor, content in (("Vega", first), ("Lira", second), ("Iris", third))]


def check_pair(doc, left, right, *, fields=5):
    panel, = elements(doc, id="comparar")
    group, = elements(panel, role="group", **{"class": "proposal-pair"})
    label = (f"Comparison of proposals {left} and {right}" if dict(doc.attributes)["lang"] == "en"
             else f"Comparación de las propuestas {left} y {right}")
    check.assertEqual(dict(group.attributes)["aria-label"], label)
    cards = list(elements(group, "article"))
    check.assertEqual([dict(c.attributes)["id"] for c in cards], [f"propuesta-{n}" for n in (left, right)])
    vs, = elements(panel, "span", **{"class": "versus"})
    check.assertEqual(vs.children, ["VS"])
    labels = [[h.children for h in elements(card, "h5")] for card in cards]
    check.assertEqual(len(labels[0]), fields)
    check.assertEqual(labels[0], labels[1])
    return panel


def check_fields(panel, left, right, states, *, english=False, contrasts=()):
    """Cotejar el resumen, las tarjetas y cada fila móvil con los originales de la ronda."""
    labels = (("Overall objective", "Specific objectives", "Subquestions", "Assumptions", "Sources") if english
              else ("Objetivo general", "Objetivos específicos", "Subpreguntas", "Supuestos", "Fuentes"))
    extended = any("activities" in row.data for row in (left, right))
    if extended:
        labels += (("Activities by objective", "Activity criteria") if english
                   else ("Actividades por objetivo", "Criterios de las actividades"))
    groups = {
        "common": ("Same text", "Full matches") if english else ("Mismo texto", "Coincidencias completas"),
        "partial": ("Some text is shared", "Partial matches") if english else
                   ("Parte del texto se repite", "Coincidencias parciales"),
        "different": ("Different text", "Different wording") if english else ("Texto distinto", "Textos distintos"),
        "missing": ("Missing from at least one proposal", "Missing data for comparison") if english else
                   ("Sin datos en al menos una propuesta", "Faltan datos para comparar"),
    }
    empty = "None declared" if english else "Sin declarar"

    def values(data):
        objectives = data["specific_objectives"]
        result = [[data["general_objective"]], objectives,
                  [b[key] for b in data.get("branches", []) for key in ("text", "contribution")],
                  data["assumptions"], data["sources"]]
        if extended:
            actions, criteria = [], []
            for item in data.get("activities", ()):
                target = objectives[item["objective_index"]]
                actions.extend([item["text"], target])
                criteria.extend([item["criterion"], target, item["text"]])
            result.extend([actions, criteria])
        return result

    view, = elements(panel, "section", **{"class": "field-by-field"})
    rows = list(elements(view, "div", **{"class": "field-row"}))
    check.assertEqual([dict(r.attributes)["data-estado"] for r in rows], states)
    for row, label, state in zip(rows, labels, states, strict=True):
        title, = elements(row, "h5")
        tag, = elements(title, "span", **{"class": "tag"})
        check.assertEqual(title.children[0].strip(), label)
        check.assertEqual(tag.children, [groups[state][0]])
    sides = [list(elements(row, "div", **{"class": "field-side"})) for row in rows]
    for original, column in zip((left, right), zip(*sides, strict=True), strict=True):
        card, = elements(panel, id=f"propuesta-{original.sequence}")
        fields = list(elements(card, "div", **{"class": "proposal-field"}))
        for side, field, label, expected in zip(column, fields, labels, values(original.data), strict=True):
            check.assertEqual(dict(side.attributes)["data-propuesta"], str(original.sequence))
            heading, = elements(field, "h5")
            check.assertEqual(heading.children, [label])
            for cell in (side, field):
                check.assertEqual([s.children for s in elements(cell, "span", lang="und")], [[v] for v in expected])
                check.assertEqual(empty in cell, not expected)
                check.assertEqual(len(list(elements(cell, "ul"))), 1 if expected else 0)
    summary, = elements(panel, "dl", **{"class": "comparison-summary"})
    expected_groups = [(title, " · ".join(label for label, s in zip(labels, states) if s == state))
                       for state, (_, title) in groups.items() if state in states]
    expected_groups.extend(contrasts)
    check.assertEqual([(dt.children[0], dd.children[0]) for dt, dd in
                       zip(elements(summary, "dt"), elements(summary, "dd"), strict=True)], expected_groups)
    # Las marcas por valor siguen solo en las tarjetas completas.
    check.assertNotIn("In both" if english else "En ambas", view)
    check.assertNotIn("Same question, different contribution" if english else "Misma pregunta, distinto aporte", view)


def check_evidence(section, pair, rows, *, accepted=(), english=False):
    """Cada cita pertenece solo a su propuesta y al estado demostrado en este corte."""
    box, = elements(section, "div", **{"class": "evidence-summary"})
    groups = list(elements(box, "section"))
    check.assertEqual([dict(g.attributes)["data-propuesta"] for g in groups], list(map(str, pair)))
    for group, number in zip(groups, pair, strict=True):
        own = [r for r in rows if r.data["target"] == number]
        check.assertIn("Supporting evidence" if english else "Evidencia a favor", group)
        favorable, = elements(group, "dd", **{"class": "favorable"})
        check.assertEqual(favorable.children, ["No support recorded." if english else "Sin registros de apoyo."])
        approved = [r for r in own if r.sequence in accepted]
        check.assertTrue(all(r.data["action"] == "corregir" for r in approved))
        heading = "Corrections accepted in the trial" if english else "Correcciones aceptadas en el ensayo"
        check.assertEqual(heading in group, bool(approved))
        for kind, chosen in (("against", [r for r in own if r.data["action"] == "refutar"]),
                             ("accepted", approved),
                             ("changes", [r for r in own if r.data["action"] in ("ampliar", "corregir")
                                          and r.sequence not in accepted])):
            cells = list(elements(group, "dd", **{"class": kind}))
            if kind == "accepted" and not chosen:
                check.assertEqual(cells, [])
                continue
            cell, = cells
            check.assertEqual([(dict(s.attributes).get("lang"), s.children) for s in elements(cell, "span")],
                              [(r.data.get("language", "und"), [r.data["evidence"]]) for r in chosen])
            check.assertEqual([dict(link.attributes)["href"] for link in elements(cell, "a")],
                              [f"#comentario-{r.sequence}" for r in chosen])
            if kind == "against":
                check.assertEqual(("Refutation" if english else "Refutación") in cell, bool(chosen))
                check.assertEqual(("No evidence against" if english else "No consta evidencia en contra") in cell,
                                  not chosen)
            if kind == "changes":
                check.assertEqual(("No other suggestions." if english else "Sin otras sugerencias.") in cell,
                                  not chosen)
    check.assertIn("The number of comments does not indicate agreement or consensus." if english else
                   "La cantidad de comentarios no indica acuerdo ni consenso.", section)


def change_pair(browser, url, panel, params, ids, new_pair):
    """Enviar los controles del formulario conservando incluso los nombres duplicados."""
    form, = elements(panel, "form", action="#comparar", method="get")
    controls = [(dict(i.attributes)["name"], dict(i.attributes)["value"]) for i in elements(form, "input")]
    selects = list(elements(form, "select"))
    check.assertEqual([dict(s.attributes)["name"] for s in selects], ["primera", "segunda"])
    for select, number in zip(selects, new_pair, strict=True):
        name = dict(select.attributes)["name"]
        choices = list(elements(select, "option"))
        check.assertEqual([dict(v.attributes)["value"] for v in choices], list(map(str, ids)))
        choice, = [v for v in choices if "selected" in dict(v.attributes)]
        check.assertEqual(dict(choice.attributes)["value"], str(params[name]))
        controls.append((name, dict(choices[ids.index(number)].attributes)["value"]))
    check.assertCountEqual([name for name, _ in controls], list(params))
    expected = dict(params, primera=new_pair[0], segunda=new_pair[1])
    query = urlencode(controls)
    check.assertEqual(parse_qs(query), {k: [str(v)] for k, v in expected.items()})
    response = browser.get(url + "?" + query)
    check.assertEqual(response.status_code, 200)
    doc = parse_html(response.content.decode())
    check_pair(doc, *new_pair)
    check.assertEqual(parse_qs(urlsplit(language_destination(doc)).query), parse_qs(query))
    return doc


def switch_pair_to_english(browser, doc, params):
    target = language_destination(doc)
    share, = elements(doc, id="share")
    check.assertEqual(urlsplit(dict(share.attributes)["value"]).query, urlsplit(target).query)
    check.assertEqual(parse_qs(urlsplit(target).query), {k: [str(v)] for k, v in params.items()})
    redirect = submit(browser, "/idioma/", dict(language="en", next=target))
    check.assertEqual((redirect.status_code, redirect.url), (302, target))
    response = browser.get(redirect.url)
    check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, "en"))
    english = parse_html(response.content.decode())
    check.assertEqual(language_destination(english), target)
    return english


def check_unrelated_events(project, extension, correction):
    """Una refutación o aceptación necesita la referencia y la autoría correctas."""
    from django.db import transaction
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.rondas import public_round

    args = project.pk, project.root_id
    with editing(project.pk) as locked:
        for actor, number in (("Lira", extension.sequence), ("Lira", correction.sequence),
                              ("Iris", str(correction.sequence)), ("Iris", 999), ("Iris", None)):
            append(locked, project.root_id, kind="trial.correction", actor_id=actor,
                   reason="Aceptación sin respaldo", data={"comment": number})
        append(locked, project.root_id, kind="trial.review", actor_id="Nadir",
               reason="Dictamen sobre una propuesta", data={"target": correction.data["target"]})
        invalid = append(locked, project.root_id, kind="round.comment", actor_id="Iris",
                         reason="Refutación sin destino válido",
                         data=dict(action="refutar", target=str(extension.data["target"]), evidence="Cita sin destino"))
        check.assertEqual(public_round(*args, with_milestones=True)["corrections"], {})
        for view in ("arbol", "red"):
            response = client().get(f"/p/{project.pk}/", {"vista": view})
            check.assertEqual(response.status_code, 200)
            html = response.content.decode()
            check.assertIn("Corrección sugerida", html)
            for text in ("Aceptación sin respaldo", "Corrección aceptada", "Dictamen simulado", "Nadir",
                         invalid.reason, invalid.data["evidence"], f'id="comentario-{invalid.sequence}"',
                         f'id="actividad-{invalid.sequence}"'):
                check.assertNotIn(text, html)
        transaction.set_rollback(True)


def accepted_correction(project, ids, discussion):
    """La aceptación se refiere a un comentario, incluso si otra sugerencia cita lo mismo."""
    from django.db import transaction
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.rondas import compare_proposals, discuss, public_round, trial_corrections

    a, b, c = ids
    _, objection, correction = discussion
    args = project.pk, project.root_id
    with editing(project.pk) as locked:
        similar = discuss(*args, actor_id="Vega", target=c, action="corregir",
                          comment=correction.reason, evidence=correction.data["evidence"])
        # Ni siquiera la autoría de la propuesta puede convertir una refutación en corrección.
        invalid = append(locked, project.root_id, kind="trial.correction", actor_id="Vega",
                         reason="Refutación asumida", data={"comment": objection.sequence})
        acceptance = append(locked, project.root_id, kind="trial.correction", actor_id="Iris",
                            reason="Exclude breaks", data={"comment": correction.sequence, "language": "en"})
        before = public_round(*args, until=invalid.sequence, with_milestones=True)
        after = public_round(*args, until=acceptance.sequence, with_milestones=True)
        check.assertEqual(before["corrections"], {})
        check.assertFalse(trial_corrections(*args, before, invalid.sequence, rows=[acceptance]))
        check.assertEqual(list(after["corrections"]), [correction.sequence])
        check.assertEqual(before["proposals"], after["proposals"])
        check.assertEqual(before["comments"], after["comments"])
        fixed, refuted = compare_proposals(after, (str(c), str(a)))["evidence"]
        check.assertEqual([r["sequence"] for r in fixed["accepted"]], [correction.sequence])
        check.assertEqual([r["sequence"] for r in fixed["changes"]], [similar.sequence])
        check.assertEqual([r["sequence"] for r in refuted["against"]], [objection.sequence])
        check.assertFalse(refuted["accepted"])
        for cut, pair in ((invalid.sequence, (c, a)), (acceptance.sequence, (c, a)),
                          (acceptance.sequence, (a, b))):
            visible = cut == acceptance.sequence
            params = dict(pregunta="P1", vista="red", primera=pair[0], segunda=pair[1], corte=cut)
            browser = client()
            response = browser.get(f"/p/{project.pk}/", params)
            check.assertEqual((response.status_code, response.headers["Content-Language"]), (200, "es"))
            spanish = parse_html(response.content.decode())
            english = switch_pair_to_english(browser, spanish, params)
            for lang, doc in (("es", spanish), ("en", english)):
                check_pair(doc, *pair)
                section, = elements(doc, id="comentarios-par")
                check_evidence(section, pair, (*discussion, similar), english=lang == "en",
                               accepted=(correction.sequence,) if visible else ())
                check.assertNotIn(invalid.reason, doc)
                check.assertEqual(acceptance.reason in doc, visible)
                check.assertEqual(acceptance.reason in section, visible and c in pair)
                summary, = elements(doc, id="sintesis-debate")
                check.assertEqual(correction.reason in summary, visible)
                check.assertEqual(bool(list(elements(summary, "a", href=f"#aceptacion-{acceptance.sequence}"))),
                                  visible)
                check.assertIn("Not assessed" if lang == "en" else "Sin evaluar", summary)
                proposals, = elements(summary, **{"class": "debate-elements"})
                check.assertNotIn(correction.reason, proposals)
                check.assertFalse(any(elements(doc, "dl", **{"class": "decision-record"})))
                note, = elements(doc, id=f"comentario-{correction.sequence}")
                other, = elements(doc, id=f"comentario-{similar.sequence}")
                challenge, = elements(doc, id=f"comentario-{objection.sequence}")
                absent = "No acceptance is recorded" if lang == "en" else "No consta la aceptación"
                check.assertEqual(absent in note, not visible)
                check.assertIn(absent, other)
                check.assertNotIn(absent, challenge)
                check.assertNotIn(acceptance.reason, other)
                if visible:
                    check.assertTrue(any(elements(note, id=f"aceptacion-{acceptance.sequence}")))
                    check.assertIn("Iris accepts Lira’s correction" if lang == "en" else
                                   "Iris acepta la corrección de Lira", summary)
                    check.assertEqual(str(summary).count(correction.reason), 1)
                    reason, = elements(note, "bdi", lang="en")
                    check.assertEqual(reason.children, [acceptance.reason])
                    check.assertIn("Iris accepts Lira’s correction in the trial." if lang == "en" else
                                   "Iris acepta la corrección de Lira en el ensayo.", note)
                    check.assertIn("does not validate" if lang == "en" else "no valida", note)
                    activity, = elements(doc, id=f"actividad-{acceptance.sequence}")
                    check.assertTrue(any(elements(activity, "time", datetime=acceptance.occurred_at.isoformat())))
                    if c in pair:
                        cell, = elements(section, "dd", **{"class": "accepted"})
                        check.assertIn("Iris", cell)
                        check.assertIn(("Acceptance" if lang == "en" else "Aceptación") +
                                       f" {acceptance.sequence}", cell)
        check_live_summary(project, invalid.sequence, acceptance.sequence, f"aceptacion-{acceptance.sequence}")
        transaction.set_rollback(True)


def check_live_summary(project, before, after, destination):
    """Los hitos públicos cambian la síntesis sin fabricar mensajes en el canal."""
    endpoint = f"/p/{project.pk}/canal/P1/1/"
    browser = client()
    batch = browser.get(endpoint, {"despues": before})
    check.assertEqual(batch.status_code, 200)
    page = parse_html(batch.content.decode())
    messages, = elements(page, id="mensajes")
    check.assertEqual(dict(messages.attributes)["data-cursor"], str(after))
    check.assertEqual(dict(messages.attributes)["data-count"], "0")
    check.assertFalse(any(elements(messages, "li")))
    summary, = elements(page, id="sintesis-debate")
    check.assertTrue(any(elements(summary, "a", href="#" + destination)))
    check.assertEqual(browser.get(endpoint, {"despues": after}).status_code, 204)
