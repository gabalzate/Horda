"""T038 y T043. Valoraciones independientes del ejemplo público de La Horda."""
from dataclasses import replace
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from itertools import product
from pathlib import Path
import re
import sys
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.html import parse_html

from pruebas.idioma_case import elements, language_destination
from pruebas.paginacion_case import href, one
from pruebas.portal_case import administrator, check, client, setup, submit
from servidor.integridad.independencia import Evidence, Observation


GRADES = dict(rigor=5, evidence=4, utility=5, reproducibility=5)
REASON = ("Vega identificó el cobro por turno en E124 y corrigió la comparación. "
          "El cálculo se reproduce para dos y cuatro horas. La cláusula procede de una sola fuente.")


def sample_review(project_id, event_id, edition, number, *, reviewer="Nilo", author="Vega", skill="costes"):
    """Permiso y vínculos ficticios del anfitrión para un solo aporte."""
    from servidor.agentes.mercado import Session

    session = Session(reviewer, "sesion-privada-del-revisor", frozenset({skill}), 30, 2000,
                      questions=frozenset({"P30"}))

    def permit(pid, eid, candidate, entry, specialty):
        return (pid, eid, candidate, entry, specialty) == (project_id, event_id, session, number, skill)

    def evidence(pid, eid, entry, candidate, manifest):
        check.assertTrue(permit(pid, eid, candidate, entry, skill))
        links = dict(author_operator=Observation("distinct", "L401"),
                     founder_operator=Observation("distinct", "L402"),
                     conflict=Observation("none_found", "L403"),
                     exposure=Observation("none_found", "L404"),
                     primary_source=Observation("shared", "L405"))
        return Evidence(manifest, reviewer, frozenset({author}), frozenset({"Fundador"}), links), False

    return dict(edition=edition, number=number, skill=skill, session=session, permission=permit,
                evidence_for=evidence, declaration=[], grades=GRADES.copy(), reason=REASON)


def example(project_id, event_id, article):
    from servidor.conocimiento.valoracion import record

    options = sample_review(project_id, event_id, article["edition"], article["objection"])
    return record(project_id, event_id, **options)


def arithmetic():
    from servidor.conocimiento.valoracion import score

    check.assertEqual(score(GRADES), Decimal("4.7"))
    check.assertEqual(score(dict.fromkeys(GRADES, 0)), 0)
    for key, expected in zip(GRADES, ("1.5", "1.5", "1.3", "0.8")):
        one = dict.fromkeys(GRADES, 0)
        one[key] = 5
        check.assertEqual(score(one), Decimal(expected))
        check.assertIsNone(score(dict(GRADES, **{key: None})))
        check.assertIsNone(score({k: v for k, v in GRADES.items() if k != key}))
    omitted = dict(reproducibility="Solo se contrasta la cláusula documental.")
    partial = dict(rigor=5, evidence=4, utility=5)
    check.assertEqual(score(partial, inapplicable=omitted), Decimal("4.6"))
    check.assertIsNone(score(dict(partial, utility=None), inapplicable=omitted))
    check.assertIsNone(score({}, inapplicable=dict.fromkeys(GRADES, "No corresponde.")))
    check.assertEqual(score(dict(utility=3), inapplicable=dict(omitted, rigor="Texto", evidence="Texto")), 3)
    for invalid in (-1, 6, "5", 1.5, True, False):
        with check.assertRaises(ValueError):
            score(dict(GRADES, evidence=invalid))
    for grades, exclusions in ((GRADES, omitted), (partial, {"reproducibility": " "}),
                               (GRADES, {"extra": "Otra"}), (dict(GRADES, extra=5), None)):
        with check.assertRaises(ValueError):
            score(grades, inapplicable=exclusions)


def calculations():
    """Contrastar todos los estados de los cuatro criterios con un cálculo entero independiente."""
    from servidor.conocimiento.valoracion import _calculation, _changes, _criteria, _shift, score

    def decimal(value):
        return Decimal(value.numerator) / value.denominator

    def costs(grades, omitted=None):
        return dict(_calculation(_criteria(grades, omitted)), skill="costes")

    base = costs(GRADES)
    references = (base, costs(dict(rigor=5, evidence=4, utility=5), {"reproducibility": "Texto"}),
                  costs(dict(utility=3, reproducibility=2), dict(rigor="Texto", evidence="Texto")))
    weights = dict(rigor=30, evidence=30, utility=25, reproducibility=15)
    old = {k: Fraction(weights[k] * GRADES[k], 100) for k in weights}
    for states in product((*range(6), None, "excluded"), repeat=4):
        values = dict(zip(weights, states))
        excluded = {k: "No procede." for k, value in values.items() if value == "excluded"}
        grades = {k: v for k, v in values.items() if k not in excluded}
        result = costs(grades, excluded)
        denominator = sum(weights[k] for k in grades)
        check.assertEqual(result["weight"], denominator)
        complete = bool(denominator) and None not in grades.values()
        if complete:
            numerator = sum(weights[k] * grade for k, grade in grades.items())
            expected = Decimal((20 * numerator + denominator) // (2 * denominator)) / 10
            check.assertEqual(result["weighted_sum"], numerator)
            check.assertEqual(result["total"], Decimal(numerator) / denominator)
        else:
            expected = None
            check.assertIsNone(result["weighted_sum"])
            check.assertIsNone(result["total"])
        if complete and excluded:
            check.assertEqual(result["terms"], [(grade, weights[k]) for k, grade in grades.items()])
        else:
            check.assertNotIn("terms", result)
        check.assertEqual(result["score"], expected)
        check.assertEqual(score(grades, inapplicable=excluded), expected)
        for row in result["criteria"]:
            key = row["key"]
            if key in excluded:
                check.assertIsNone(row["effective"])
                check.assertIsNone(row["points"])
            else:
                check.assertEqual(row["effective"], Decimal(weights[key] * 100) / denominator)
                check.assertEqual(row["points"], Decimal(weights[key] * grades[key]) / denominator if complete else None)
        changes, shift = _shift(base, result)
        changed = [k for k in weights if values[k] != GRADES[k]]
        check.assertEqual([c["key"] for c in changes], changed)
        if not complete:
            check.assertIsNone(shift)
            check.assertFalse(any("delta" in c for c in changes))
            continue
        new = {k: Fraction(weights[k] * grades[k], denominator) if k in grades else Fraction(0) for k in weights}
        for change in changes:
            key = change["key"]
            check.assertEqual(change["points_before"], decimal(old[key]))
            check.assertEqual(change["points_after"], decimal(new[key]))
            check.assertEqual(change["delta"], decimal(new[key] - old[key]))
        net = sum(new[k] - old[k] for k in weights)
        check.assertEqual(shift["net"], decimal(net))
        others = sum((new[k] - old[k] for k in weights if k not in changed), Fraction(0))
        check.assertEqual(shift["redistributed"], None if denominator == 100 else decimal(others))
        for reference in references:
            for left, right in ((reference, result), (result, reference)):
                entries, diff = _shift(left, right)
                unit = Decimal(1).scaleb(-diff["precision"])
                for d in [diff["net"], diff["redistributed"], *(c["delta"] for c in entries)]:
                    if d:
                        check.assertNotEqual(d.quantize(unit, ROUND_HALF_UP), 0)
                if left["total"] != right["total"]:
                    check.assertNotEqual(left["total"].quantize(unit, ROUND_HALF_UP),
                                         right["total"].quantize(unit, ROUND_HALF_UP))

    # El criterio de utilidad explica toda la caída. La comparación no
    # puede saltar a una evaluación de otra competencia.
    revised = costs(dict(GRADES, utility=4))
    (change,), shift = _shift(base, revised)
    check.assertEqual((change["key"], change["delta"], shift["net"]), ("utility", Decimal("-0.25"), Decimal("-0.25")))
    check.assertEqual((base["total"], revised["total"], revised["score"]),
                      (Decimal("4.70"), Decimal("4.45"), Decimal("4.5")))
    check.assertEqual(_shift(revised, base)[1]["net"], Decimal("0.25"))
    check.assertEqual(_shift(base, dict(revised, skill="document_review")), ([], None))
    waiting = costs(dict(GRADES, utility=None))
    documentary = dict(costs(dict(rigor=5, evidence=4, utility=5), {"reproducibility": "Solo texto."}),
                       skill="document_review")
    for cost in (base, waiting):
        check.assertEqual(_shift(cost, documentary), ([], None))
        check.assertEqual(_shift(documentary, cost), ([], None))
    for skill in (None, "", "sin_clasificar"):
        check.assertEqual(_shift(dict(base, skill=skill), dict(revised, skill=skill)), ([], None))
    for missing in (dict(score=None), dict(total=None)):
        for left, right in ((base, revised | missing), (base | missing, revised)):
            (change,), shift = _shift(left, right)
            check.assertIsNone(shift)
            check.assertNotIn("delta", change)

    # Pesos de 30/85 y cambios opuestos. Sumar cifras ya redondeadas
    # daría -0,36 y restar las notas visibles daría -0,3.
    omitted = {"reproducibility": "Solo texto."}
    earlier = costs(dict(rigor=5, evidence=4, utility=5), omitted)
    later = costs(dict(rigor=3, evidence=5, utility=5), omitted)
    changes, shift = _shift(earlier, later)
    check.assertEqual([(c["key"], c["delta"]) for c in changes],
                      [("rigor", Decimal(-60) / 85), ("evidence", Decimal(30) / 85)])
    check.assertEqual(shift["net"], Decimal(-30) / 85)
    cents = Decimal("0.01")
    check.assertEqual(sum(c["delta"].quantize(cents, ROUND_HALF_UP) for c in changes), Decimal("-0.36"))
    check.assertEqual(shift["net"].quantize(cents, ROUND_HALF_UP), Decimal("-0.35"))
    check.assertEqual(later["score"] - earlier["score"], Decimal("-0.3"))
    balanced = costs(dict(rigor=4, evidence=5, utility=5), omitted)
    check.assertEqual(_shift(earlier, balanced)[1]["net"], 0)
    low = costs(dict(rigor=0, evidence=1, utility=1), omitted)
    high = costs(dict(rigor=0, evidence=0, utility=2, reproducibility=1))
    for left, right, sign in ((low, high, 1), (high, low, -1)):
        _, shift = _shift(left, right)
        check.assertEqual(shift["net"], Decimal(sign) / 340)
        check.assertEqual(shift["precision"], 3)
    # Ambos redondean a 4,7. La variación se calcula antes de redondear.
    near = costs(dict(rigor=5, evidence=5, utility=4), omitted)
    check.assertEqual(near["score"], base["score"])
    check.assertEqual(_shift(base, near)[1]["net"], Decimal(1) / 170)
    fours = costs(dict.fromkeys(GRADES, 4))
    text_only = costs(dict(rigor=4, evidence=4, utility=4), omitted)
    (excluded,), spread = _shift(fours, text_only)
    check.assertEqual((excluded["delta"], spread["redistributed"], spread["net"]),
                      (Decimal("-0.6"), Decimal("0.6"), 0))
    rendered_shifts(earlier, later, balanced, low, high, base, near, fours, text_only, costs)

    def criteria(grade, excluded=None):
        return costs(grade, excluded)["criteria"]

    original = criteria(GRADES)
    pending = criteria(dict(GRADES, reproducibility=None))
    document = criteria(dict(rigor=5, evidence=4, utility=5), {"reproducibility": "Solo texto."})
    check.assertEqual(_changes(original, original), [])
    change, = _changes(pending, document)
    check.assertEqual(change["key"], "reproducibility")
    check.assertIsNone(change["before"]["omitted"])
    check.assertEqual(change["after"]["omitted"], "Solo texto.")


def rendered_shifts(earlier, later, balanced, low, high, base, near, fours, text_only, costs):
    from uuid import uuid4
    from django.template.loader import render_to_string
    from django.utils.timezone import now
    from django.utils.translation import override
    from servidor.conocimiento.valoracion import _shift

    reason = "Referencia de ensayo " + "sin_espacios_" * 12 + " con decimales 0,352941 y 0.352941. Fin del motivo."
    zero, unit, more = (costs(dict(GRADES, utility=grade)) for grade in (0, 4, 5))
    for left, right, es, en in (
        (zero, unit, "+1,00 punto", "+1.00 point"),
        (unit, zero, "−1,00 punto", "−1.00 point"),
        (zero, more, "+1,25 puntos", "+1.25 points"),
        (more, zero, "−1,25 puntos", "−1.25 points"),
        (earlier, later, "−0,35 puntos", "−0.35 points"),
        (earlier, balanced, "Sin variación", "No change"),
        (low, high, "+0,003 puntos", "+0.003 points"),
        (high, low, "−0,003 puntos", "−0.003 points"),
        (base, near, "+0,01 puntos", "+0.01 points"),
        (near, base, "−0,01 puntos", "−0.01 points"),
        (fours, text_only, "Sin variación", "No change"),
        (text_only, fours, "Sin variación", "No change"),
    ):
        changes, shift = _shift(left, right)
        prior = dict(left, instant=now(), reason="Ensayo", edition="v1", source=uuid4(), changes=changes,
                     shift=shift, skill="costes", sequence=2)
        current = dict(right, label="Revisión de costes", reason=reason, sequence=5, skill="costes")
        for lang, expected in (("es", es), ("en", en)):
            with override(lang):
                context = dict(tracking=dict(project_id="ensayo", question_id="P1"), review=prior, current_grade=current)
                page = parse_html(render_to_string("portal/desglose.html", context))
                check.assertIn(expected, one(page, "p", **{"class": "net-change"}))
                block = one(page, "div", **{"class": "grade-change"})
                check.assertIn(reason, one(block, "p", **{"class": "current-reason"}))
                weights = list(elements(page, "small", **{"class": "effective"}))
                check.assertEqual(len(weights), 3 if left["weight"] == 85 else 0)
                if weights:
                    check.assertIn("30/85 ≈ 35,29 %" if lang == "es" else "30/85 ≈ 35.29 %", weights[0])
                text = " ".join(re.sub("<[^>]+>", " ", str(block)).split())
                check.assertNotRegex(text, r"[-−+]0(?:[.,]0+)?(?![\d.,])|-\d")
                contributions = list(elements(block, "small", **{"class": "contribution"}))
                check.assertEqual(len(contributions), len(changes))
                if left is zero or right is zero:
                    # Comprobar el sufijo entero. «punto» también sería prefijo de «puntos».
                    net = one(block, "p", **{"class": "net-change"})
                    check.assertTrue(net.children[-1].endswith(expected))
                    label = expected[1:]
                    if lang == "es":
                        phrase = f"Aporta {label} {'más' if left is zero else 'menos'}."
                    elif left is zero:
                        phrase = "Contributes 1.00 more point." if right is unit else "Contributes 1.25 more points."
                    else:
                        phrase = "Contributes 1.00 point less." if left is unit else "Contributes 1.25 fewer points."
                    check.assertIn(phrase, contributions[0])
                    points = list(elements(page, "dd", **{"class": "points"}))
                    original = ("0,00 puntos" if lang == "es" else "0.00 points") if left is zero else label
                    check.assertEqual(points[2].children, [original])
                if left is earlier and right is later:
                    for row, values in zip(contributions, (("0,71", "1,76 → 1,06"), ("0,35", "1,41 → 1,76")), strict=True):
                        for value in values:
                            check.assertIn(value if lang == "es" else value.replace(",", "."), row)
                if left is fours or right is fours:
                    sign = "+" if left is fours else "−"
                    check.assertIn(f"diferencia de {sign}0,60 puntos" if lang == "es" else
                                   f"combined difference of {sign}0.60 points", text)
                if left is base:
                    check.assertIn("4,70 → 4,71" if lang == "es" else "4.70 → 4.71", text)
                    # Un desglose de otro corte no debe recuperar variaciones si falta una nota.
                    for side in ("review", "current_grade"):
                        for missing in (dict(score=None), dict(total=None)):
                            partial = context | {side: context[side] | missing}
                            page = render_to_string("portal/desglose.html", partial)
                            check.assertNotIn('class="net-change"', page)
                            check.assertNotIn('class="contribution"', page)
                for invalid in (prior, dict(current, skill="document_review")):
                    check.assertNotIn("grade-change", render_to_string(
                        "portal/desglose.html", dict(context, current_grade=invalid)))


def independence(project, events, article):
    from servidor.agentes.models import FounderEvent
    from servidor.conocimiento.valoracion import record
    from servidor.investigacion.acciones import timeline

    key, event = project.pk, events["P30"]
    edition, number = article["edition"], article["objection"]
    rows = timeline(key)
    before = rows.last().sequence
    for who in ("Vega", "Fundador", "Vega ", "Iris", "visitante"):
        options = sample_review(key, event, edition, number, reviewer=who)
        with check.assertRaises(PermissionDenied):
            record(key, event, **options)
    options = sample_review(key, event, edition, number)
    session = options["session"]
    # Incluso un reintento idéntico, con o sin el comprobante, revalida la sesión.
    first = rows.get(kind="contribution.quality")
    for previous in (None, first.sequence):
        with check.assertRaises(PermissionDenied):
            record(key, event, **dict(options, previous=previous, session=replace(session, minutes=0),
                                      permission=lambda *_: True))
    with patch.object(FounderEvent, "owns_identity", return_value=True):
        with check.assertRaises(PermissionDenied):
            record(key, event, **options)
    for invalid in (dict(permission=lambda *_: 1), dict(declaration=None),
                    dict(declaration=["financial"]), dict(skill="document_review"),
                    dict(session=replace(session, questions=frozenset({"P31"}))),
                    dict(session=replace(session, tokens=0)), dict(session=replace(session, minutes=0))):
        with check.assertRaises(PermissionDenied):
            record(key, event, **(options | invalid))
    for field, value in (("conflict", None), ("exposure", None), ("conflict", "documented"),
                         ("exposure", "documented"), ("author_operator", "shared"),
                         ("founder_operator", "shared")):
        def incomplete(*args):
            proof, _ = options["evidence_for"](*args)
            if value is None:
                del proof.links[field]
            else:
                proof.links[field] = Observation(value, "L407")
            return proof, False
        with check.assertRaises(PermissionDenied):
            record(key, event, **dict(options, evidence_for=incomplete))
    for change, exposure, error in ((dict(authors=frozenset({"Otro"})), False, PermissionDenied),
                                     (dict(manifest_sha256="0"*64), False, ValueError),
                                     (dict(reviewer="Otro"), False, ValueError),
                                     ({}, None, PermissionDenied), ({}, True, PermissionDenied)):
        def wrong(*args):
            proof, _ = options["evidence_for"](*args)
            return replace(proof, **change), exposure
        with check.assertRaises(error):
            record(key, event, **dict(options, evidence_for=wrong))
    for change in (dict(previous=True), dict(number=False), dict(reason=" "), dict(edition="a"*64)):
        with check.assertRaises(ValueError):
            record(key, event, **(options | change))
    with check.assertRaises(ValueError):
        record(key, events["P31"], **sample_review(key, events["P31"], edition, number))
    check.assertEqual(rows.last().sequence, before)


def check_share(document, path, locale):
    """Un enlace público y un único aviso, vacío hasta que se intente copiar."""
    agent, = elements(document, "aside", id="agente")
    label, = elements(agent, "label", **{"for": "url"})
    check.assertIn("Solo lectura" if locale == "es" else "Read-only", label)
    field, = elements(document, "input", type="url")
    attrs = dict(field.attributes)
    check.assertEqual((attrs["id"], attrs["value"]), ("url", "http://localhost" + path))
    check.assertIn("readonly", attrs)
    button, = elements(agent, "button")
    attrs = dict(button.attributes)
    check.assertEqual((attrs["type"], attrs["aria-controls"]), ("button", "url"))
    check.assertIn("hidden", attrs)
    check.assertEqual(button.children, ["Copiar enlace" if locale == "es" else "Copy link"])
    status, = elements(document, role="status")
    check.assertFalse(status.children)
    messages = dict(status.attributes)
    check.assertEqual(messages["data-done"], "Enlace copiado." if locale == "es" else "Link copied.")
    check.assertIn("Enlace seleccionado." if locale == "es" else "Link selected.", messages["data-select"])
    heading, = elements(agent, "h3")
    check.assertIn("Tecnología declarada" if locale == "es" else "Declared technology", heading)


def check_breakdown(impact, first, pending, current, other, locale):
    """Solo la cita completa de costes explica la variación numérica en este recorrido."""
    es = locale == "es"
    check.assertEqual(len(list(elements(impact, "p", **{"class": "net-change"}))), 1)
    check.assertEqual(len(list(elements(impact, "small", **{"class": "contribution"}))), 1)
    costs = one(impact, id=f"evaluacion-{current}")
    documents = one(impact, id=f"evaluacion-{other}")
    prior = one(costs, "details", id=f"evaluacion-{first}")
    check.assertIn("open", dict(prior.attributes))
    check.assertIn("Cómo se calculó" if es else "How the score was calculated", prior)
    addition = one(prior, "p", **{"class": "point-sum"})
    check.assertIn("1,50 + 1,20 + 1,25 + 0,75 =" if es else "1.50 + 1.20 + 1.25 + 0.75 =", addition)
    check.assertIn("4,70" if es else "4.70", one(addition, "strong"))
    check.assertIn(REASON, prior)
    if not es:
        check.assertIn("a single source", one(prior, "p", **{"class": "rationale"}))
        check.assertIn(REASON, one(prior, "p", lang="es"))
    for version, before in ((prior, "5 / 5"), (one(costs, "details", id=f"evaluacion-{pending}"),
                                              "Pendiente" if es else "Pending")):
        delta = one(version, "div", **{"class": "grade-change"})
        check.assertIn("Utilidad para la investigación" if es else "Usefulness to the research", delta)
        check.assertIn(("Antes " if es else "Before ") + before, delta)
        check.assertIn("Ahora 4 / 5" if es else "Now 4 / 5", delta)
        check.assertIn("Se verificó la utilidad para un turno." if es else
                       "Usefulness was verified for a single shift.", delta)
        check.assertNotIn("Revisión documental" if es else "Document review", delta)
        back = one(delta, "a", href=f"#evaluacion-{current}")
        check.assertIn("Ver evaluación vigente" if es else "View current evaluation", back)
        if version is prior:
            contribution = one(delta, "small", **{"class": "contribution"})
            check.assertIn("Aporta 0,25 puntos menos." if es else "Contributes 0.25 fewer points.", contribution)
            check.assertIn("1,25 → 1,00" if es else "1.25 → 1.00", contribution)
            net = one(delta, "p", **{"class": "net-change"})
            check.assertIn("Total ponderado" if es else "Weighted total", net)
            check.assertIn("4,70 → 4,45 (4,5 sobre 5)" if es else "4.70 → 4.45 (4.5 out of 5)", net)
            check.assertIn("−0,25 puntos" if es else "−0.25 points", net)
        else:
            check.assertNotIn("net-change", str(delta))
            check.assertNotIn("contribution", str(delta))
    active = one(costs, "details", **{"class": "current"})
    check.assertIn("4,45" if es else "4.45", active)
    check.assertNotIn("grade-change", str(active))
    check.assertNotIn("grade-change", str(documents))
    check.assertIn("Peso efectivo" if es else "Effective weight", documents)
    check.assertEqual(str(documents).count("30/85 ≈ 35,29 %" if es else "30/85 ≈ 35.29 %"), 2)
    check.assertIn("25/85 ≈ 29,41 %" if es else "25/85 ≈ 29.41 %", documents)
    check.assertIn("5 × 30 + 4 × 30 + 5 × 25 = 395", documents)
    quotient = one(documents, "p", **{"class": "point-sum"})
    check.assertIn("395 ÷ 85 ≈", quotient)
    check.assertIn("4,6" if es else "4.6", one(quotient, "strong"))
    check.assertEqual(len(list(elements(documents, "dd", **{"class": "points"}))), 3)


def check_citation(path, edition, first, pending, current, other, locale):
    """Seguir la cita congelada, cambiar de idioma y volver a la vigente de costes."""
    from pruebas.recorrido_case import Journey, destination

    es = locale == "es"
    walk = Journey(locale)
    published = walk.read(edition)
    link = one(published, "a", href=f"{path}#evaluacion-{first}")
    _, page = walk.follow(edition, link, f"evaluacion-{first}")
    check.assertEqual(language_destination(page), path)
    panels = [dict(node.attributes).get("id") for node in elements(page)]
    check.assertLess(panels.index("agente"), panels.index("impacto"))
    impact = one(page, id="impacto")
    for anchor in elements(impact, "a"):
        _, fragment = destination(path, href(anchor))
        walk.follow(path, anchor, fragment)
    check_breakdown(impact, first, pending, current, other, locale)
    # Una nueva lectura no promueve el dictamen histórico ni multiplica el crédito.
    again = one(walk.read(path), id="impacto")
    check.assertEqual(again, impact)
    check.assertEqual(str(again).count("2 · P30, P31"), 1)
    check.assertIn("0 de 2 con dictamen vigente" if es else "0 of 2 with a current verdict", again)
    next_path = href(link)
    response = submit(walk.browser, "/idioma/", dict(language="en" if es else "es", next=next_path))
    check.assertEqual((response.status_code, response.url), (302, next_path))
    translated = parse_html(walk.browser.get(response.url).content.decode())
    check.assertIn("4.7 out of 5" if es else "4,7 sobre 5", one(translated, id=f"evaluacion-{first}"))


def check_direct(path, cited, current, locale):
    """Entrar directamente por la cita, seguir el salto y traducir la vigente."""
    visitor = client()
    url = f"{path}#evaluacion-{cited}"
    page = parse_html(visitor.get(url, HTTP_ACCEPT_LANGUAGE=locale).content.decode())
    check.assertEqual(language_destination(page), path)
    impact = one(page, id="impacto")
    prior = one(impact, "details", id=f"evaluacion-{cited}")
    check.assertIn("open", dict(prior.attributes))
    check.assertIn(REASON, prior)
    check.assertEqual(one(impact, "p", **{"class": "net-change"}), one(prior, "p", **{"class": "net-change"}))
    anchor = href(one(prior, "a", href=f"#evaluacion-{current}"))
    target = one(impact, id=anchor[1:])
    active = one(target, "details", **{"class": "current"})
    check.assertIn("open", dict(active.attributes))
    check.assertNotIn("grade-change", str(active))
    language = "en" if locale == "es" else "es"
    response = submit(visitor, "/idioma/", dict(language=language, next=path + anchor))
    check.assertEqual((response.status_code, response.url), (302, path + anchor))
    translated = parse_html(visitor.get(response.url).content.decode())
    check.assertIn("4.5 out of 5" if language == "en" else "4,5 sobre 5", one(translated, id=anchor[1:]))


def repeated_references():
    """Una misma revisión puede referirse a varios aportes de Vega."""
    from servidor.agentes.canales import contribution_effects

    def entry(number, *reviews):
        return dict(sequence=number, tracking_id="pista", version=3, author=dict(alias="Vega"),
                    kind="objection" if number == 16 else "contribution", reviews=reviews)

    cited = dict(sequence=20, effect="cited", simulated=False)
    accepted = dict(cited, effect="accepted")
    simulated = dict(cited, sequence=22, simulated=True)
    posts = [entry(12, accepted), entry(14, cited)]
    objection = entry(16, cited, cited, simulated)
    first, second, third = contribution_effects([*posts, objection, objection])
    check.assertEqual([r["post"] for r in (first, second, third)], [12, 14, 16])
    check.assertEqual(first["recognition"], {"accepted": [20]})
    check.assertEqual(second["recognition"], {"cited": [20]})
    check.assertEqual(third["reviews"], [cited, simulated])
    check.assertEqual(third["recognition"], {"cited": [20]})
    check.assertEqual(third["simulations"], {"cited": [22]})
    for different in (entry(16, accepted), entry(16, dict(cited, simulated=True))):
        for pair in ((objection, different), (different, objection)):
            a, b, disputed = contribution_effects([*posts, *pair])
            check.assertEqual((a, b), (first, second))
            check.assertEqual(disputed["reviews"], [simulated])
            check.assertEqual(disputed["recognition"], {})
            check.assertEqual(disputed["simulations"], {"cited": [22]})


def check_cited(result, edition, number, cited, current, net):
    """T044. La edición conserva la evaluación y el motivo citados frente a la vigente."""
    citation = next(c for c in result["citations"] if c["edition"] == edition)
    frozen, = citation["credits"][number]
    check.assertEqual((frozen["sequence"], frozen["reason"], frozen["score"], frozen["skill"]),
                      (cited, REASON, Decimal("4.7"), "costes"))
    check.assertEqual([c["points"] for c in frozen["criteria"]], list(map(Decimal, ("1.50", "1.20", "1.25", "0.75"))))
    check.assertNotIn("history", frozen)
    check.assertEqual((frozen["current"], frozen["corrected"]), (current, current != cited))
    if current == cited:
        check.assertEqual((frozen["changes"], frozen["shift"]), ([], None))
    elif net is None:
        check.assertIsNone(frozen["shift"])
        check.assertTrue(frozen["changes"])
        check.assertFalse(any("delta" in c for c in frozen["changes"]))
    else:
        check.assertEqual(frozen["shift"]["net"], net)
    # La cita no añade crédito: la lista de aportes seleccionados no cambia.
    check.assertLessEqual(set(citation["credits"]), {c["number"] for c in result["selected"]})
    return frozen


def exercise(admin, *, capture=None):
    from django.db import transaction
    from pruebas.asignacion_aportes_case import simultaneous
    from pruebas.correccion_case import exercise as reopen
    from servidor.agentes.canales import post, public_tracking
    from servidor.conocimiento.contribuciones import _uses, _verified_credits, credit, impact
    from servidor.conocimiento.publicacion import published
    from servidor.conocimiento.valoracion import KIND, cited_quality, quality, record
    from servidor.integridad import dictamen
    from servidor.investigacion.acciones import timeline
    from pruebas.replica_case import join

    project, events, edition = reopen(admin=admin, visible=True)
    key, event = project.pk, events["P30"]
    base = published(project)
    check.assertEqual((base["cited"], base["updated"]), (39, 49))
    article = base["article"]
    rows = timeline(key)
    credits = article["credits"]
    objection = credits[1]
    for repeated in ([dict(objection, alias="Copia"), *credits, objection], [*credits, objection, objection]):
        check.assertEqual(_verified_credits(key, repeated, base["cited"]), credits)
    destinations = set(article["destinations"])
    check.assertEqual(_uses(dict(article, claims=article["claims"] * 2), destinations),
                      _uses(article, destinations))
    with transaction.atomic():
        writer, _ = join(key, event, "Luz")
        message = post(key, event, session=writer, request_id="unidad", kind="message", body="¿Qué cubre el turno?")
        extra = [credit(post(key, event, session=writer, request_id=str(i), kind="contribution",
                             source_id=article["source"], message_sequence=message["sequence"], body=body),
                        "original") for i, body in enumerate(("El turno cubre cuatro horas.", "Se factura entero."))]
        check.assertNotEqual(extra[0]["number"], extra[1]["number"])
        check.assertEqual(_verified_credits(key, [*extra, objection, objection], rows.last().sequence),
                          [*extra, objection])
        check.assertEqual(_verified_credits(key, extra, base["cited"]), [])
        transaction.set_rollback(True)
    url = f"/p/{key}/ediciones/{edition}/"
    if capture:
        capture("reopen", url)
    number = article["objection"]
    first = rows.get(kind=KIND)
    check.assertLess(first.sequence, base["cited"])
    check.assertEqual(first.data["assessment"]["declared"], [])
    check.assertEqual(first.data["assessment"]["links"]["conflict"]["reference"], "L403")
    check.assertIsNone(first.data["assessment"]["verdict"])
    check.assertTrue(first.data["assessment"]["eligible_external"])
    check.assertEqual(first.data["version"], first.event.version)
    check.assertEqual(first.actor_id, "Nilo")
    state = dictamen.state(key, event)
    check.assertEqual(state["state"], "open")
    receipt = public_tracking(key, article["credits"][1]["tracking"])
    for mismatch in (dict(event_id=events["P31"]), dict(version=receipt["version"]+1),
                     dict(sequence=receipt["sequence"]+1), dict(author={"agent_id": "Otro"})):
        check.assertIsNone(impact(project, receipt | mismatch))
    check.assertIsNone(impact(project, receipt, until=base["cited"]-1))
    original = impact(project, receipt, until=base["cited"])
    grade, = original["selected"][0]["quality"]
    check.assertEqual(grade["score"], Decimal("4.7"))
    check.assertEqual([c["points"] for c in grade["criteria"]], list(map(Decimal, ("1.50", "1.20", "1.25", "0.75"))))
    check.assertEqual(original["standing"]["current"], 1)
    check_cited(original, article["edition"], number, first.sequence, first.sequence, None)
    check_cited(impact(project, receipt), article["edition"], number, first.sequence, first.sequence, None)
    check.assertEqual(impact(project, receipt)["standing"]["current"], 0)
    check.assertEqual(impact(project, receipt)["selected"], original["selected"])
    check.assertEqual(quality(key, [number, number], until=first.sequence-1), {})
    check.assertEqual(quality(key, [number, number]), {number: [grade]})
    independence(project, events, article)
    check.assertEqual(dictamen.state(key, event), state)
    check.assertEqual(quality(key, [number]), {number: [grade]})

    # Otra entrada y una copia literal en el canal no son el aporte citado.
    copier, other_receipt = join(key, event, "Copia")
    copied = post(key, event, session=copier, request_id="otra", kind="objection",
                  target_sequence=article["credits"][0]["number"], target_version=receipt["version"],
                  body=rows.get(sequence=number).reason, source_id=article["source"])
    with check.assertRaises(ValueError):
        record(key, event, **sample_review(key, event, edition, copied["sequence"], author="Copia"))
    check.assertIsNone(impact(project, public_tracking(key, other_receipt["tracking_id"])))
    check.assertEqual(quality(key, [copied["sequence"]]), {})
    state = dictamen.state(key, event)  # La nueva objeción sí cambia el debate.
    check.assertEqual(example(key, event, article), first.sequence)
    check.assertEqual(rows.filter(kind=KIND).count(), 1)
    options = sample_review(key, event, edition, number, reviewer="Olmo")
    with transaction.atomic():
        record(key, event, **dict(options, previous=first.sequence, grades=dict(GRADES, rigor=4)))
        current, = quality(key, [number])[number]
        prior, = current["history"]
        change, = prior["changes"]
        check.assertEqual((change["key"], change["delta"]), ("rigor", Decimal("-0.30")))
        shift = prior["shift"]
        check.assertEqual((shift["net"], shift["redistributed"], shift["spread_sign"]),
                          (Decimal("-0.30"), None, ""))
        transaction.set_rollback(True)
    incomplete = dict(options, previous=first.sequence, grades=dict(GRADES, utility=None),
                      reason="Falta comprobar el efecto en la comparación.")
    with transaction.atomic():
        pending_review = record(key, event, **incomplete)
        # Una nota explícita de cero se muestra aunque haya un pendiente en el historial.
        zero = record(key, event, **dict(options, previous=pending_review, grades=dict.fromkeys(GRADES, 0)))
        for locale, score, waiting, prior in (
            ("es", "0,0 sobre 5", "Pendiente de evaluación", "Evaluaciones anteriores"),
            ("en", "0.0 out of 5", "Awaiting evaluation", "Previous evaluations"),
        ):
            page = client().get(receipt["tracking_url"], HTTP_ACCEPT_LANGUAGE=locale).content.decode()
            active, history = page.split(f'id="evaluacion-{zero}"', 1)[1].split(prior, 1)
            check.assertIn(score, active)
            check.assertIn("0,00 + 0,00 + 0,00 + 0,00" if locale == "es" else "0.00 + 0.00 + 0.00 + 0.00", active)
            check.assertNotIn(waiting, active)
            check.assertIn(waiting, history)
            document = parse_html(page)
            middle = one(document, "details", id=f"evaluacion-{pending_review}")
            check.assertFalse(any(elements(middle, "p", **{"class": "net-change"})))
            cited = one(document, "details", id=f"evaluacion-{first.sequence}")
            net = one(cited, "p", **{"class": "net-change"})
            check.assertIn("4,70 → 0,00" if locale == "es" else "4.70 → 0.00", net)
            check.assertIn("−4,70 puntos" if locale == "es" else "−4.70 points", net)
            frozen = client().get(url, HTTP_ACCEPT_LANGUAGE=locale).content.decode()
            check.assertIn("4,7 sobre 5" if locale == "es" else "4.7 out of 5", frozen)
            check.assertNotIn(score, frozen)
            check.assertIn(f'#evaluacion-{first.sequence}', frozen)
            check.assertNotIn(f'#evaluacion-{zero}', frozen)
        zero_grade, = quality(key, [number])[number]
        middle, cited = zero_grade["history"]
        check.assertIsNone(middle["shift"])
        check.assertEqual((cited["score"], cited["reason"], cited["shift"]["net"]),
                          (Decimal("4.7"), REASON, Decimal("-4.70")))
        check.assertEqual(impact(project, receipt, until=base["cited"]), original)
        # La nota vigente pasa a cero, pero la edición sigue citando 4,7 y su motivo.
        check_cited(impact(project, receipt), article["edition"], number, first.sequence, zero, Decimal("-4.70"))
        transaction.set_rollback(True)
    with transaction.atomic():
        # Excluir los cuatro criterios no equivale a otorgar cuatro ceros.
        omitted = record(key, event, **dict(options, previous=first.sequence, grades={},
                                            inapplicable=dict.fromkeys(GRADES, "La revisión solo examina el texto.")))
        for locale in ("es", "en"):
            page = client().get(receipt["tracking_url"], HTTP_ACCEPT_LANGUAGE=locale)
            block = one(parse_html(page.content.decode()), id=f"evaluacion-{omitted}")
            details = one(block, "details", **{"class": "current"})
            check.assertIn("Ningún criterio es aplicable" if locale == "es" else "No criteria apply", details)
            check.assertFalse(any(elements(details, "dd", **{"class": "points"})))
            check.assertFalse(any(elements(details, "p", **{"class": "point-sum"})))
        transaction.set_rollback(True)
    check.assertEqual(quality(key, [number]), {number: [grade]})
    pending, retry = simultaneous(lambda _: record(key, event, **incomplete), (1, 2))
    check.assertEqual(pending, retry)
    connection.close()
    check.assertEqual(record(key, event, **incomplete), pending)
    check.assertEqual(record(key, event, **dict(incomplete, previous=pending)), pending)
    with check.assertRaises(ValueError):
        example(key, event, article)
    with check.assertRaises(ValueError):
        record(key, event, **dict(incomplete, grades=GRADES))
    check.assertEqual(impact(project, receipt, until=base["cited"]), original)
    check.assertIsNone(quality(key, [number])[number][0]["score"])
    # Una vigente pendiente no borra la cita ni inventa una variación.
    check_cited(impact(project, receipt), article["edition"], number, first.sequence, pending, None)
    browser = client()
    link = receipt["tracking_url"]
    if capture:
        capture("pending", url)
    pending_view = browser.get(link).content.decode().split('id="impacto"', 1)[1]
    current, history = pending_view.split("Evaluaciones anteriores", 1)
    check.assertIn("Pendiente de evaluación", current)
    check.assertNotIn("4,7 sobre 5", current)
    check.assertNotIn('class="points"', current)
    check.assertIn("No se calcula una nota parcial.", current)
    check.assertIn("4,7 sobre 5", history)
    doc = sample_review(key, event, edition, number, skill="document_review")
    documentary = dict(doc, grades=dict(rigor=5, evidence=4, utility=5),
                       reason="Se contrastó el pasaje citado.",
                       inapplicable={"reproducibility": "La revisión solo examina el texto."})
    # Revisar el mismo texto durante la espera, sin alterar la secuencia
    # de la edición que después se consulta desde la vista de impacto.
    with transaction.atomic():
        valid = record(key, event, **documentary)
        check.assertIsNone(rows.get(sequence=valid).data["previous"])
        costs, documents = quality(key, [number])[number]
        check.assertEqual(quality(key, [number], until=pending)[number], [costs])
        check.assertEqual((costs["sequence"], costs["score"], costs["total"]), (pending, None, None))
        prior, = costs["history"]
        change, = prior["changes"]
        check.assertEqual((prior["sequence"], prior["shift"], change["key"]), (first.sequence, None, "utility"))
        check.assertNotIn("delta", change)
        check.assertEqual((documents["sequence"], documents["total"], documents["history"]),
                          (valid, Decimal(395) / 85, []))
        for lang, label, old, score in (("es", "Pendiente de evaluación", "4,7 sobre 5", "4,6 sobre 5"),
                                        ("en", "Awaiting evaluation", "4.7 out of 5", "4.6 out of 5")):
            page = parse_html(browser.get(link, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
            impact_block = one(page, id="impacto")
            check.assertFalse(any(elements(impact_block, "p", **{"class": "net-change"})))
            waiting, complete = (one(impact_block, id=f"evaluacion-{seq}") for seq in (pending, valid))
            check.assertIn(label, waiting)
            check.assertIn(old, waiting)
            check.assertNotIn(score, waiting)
            check.assertIn(score, complete)
            check.assertNotIn(label, complete)
            check.assertNotIn("grade-change", str(complete))

        # Dos cadenas simultáneas. La corrección documental no sustituye
        # la valoración de costes pendiente, ni al revés.
        corrected = record(key, event, **dict(documentary, previous=valid,
                                               grades=dict(documentary["grades"], evidence=5)))
        latest = record(key, event, **dict(options, previous=pending, grades=dict(GRADES, utility=4)))
        amended, updated = quality(key, [number])[number]
        check.assertEqual([h["sequence"] for h in updated["history"]], [valid])
        check.assertEqual([h["sequence"] for h in amended["history"]], [pending, first.sequence])
        check.assertEqual(quality(key, [number], until=corrected)[number], [costs, updated])
        check.assertEqual(quality(key, [number], until=valid)[number], [costs, documents])
        frozen, cited_doc = cited_quality([amended, updated], cut=valid)
        check.assertEqual((frozen["sequence"], frozen["current"], frozen["score"], frozen["shift"]),
                          (pending, latest, None, None))
        check.assertEqual((cited_doc["sequence"], cited_doc["current"], cited_doc["shift"]["net"]),
                          (valid, corrected, Decimal(30) / 85))
        transaction.set_rollback(True)

    def update(who):
        proposal = sample_review(key, event, edition, number, reviewer=who)
        try:
            return record(key, event, **dict(proposal, previous=pending, grades=dict(GRADES, utility=4),
                                              reason="Se verificó la utilidad para un turno."))
        except ValueError as exc:
            check.assertIn("última revisión", str(exc))
            return None

    results = simultaneous(update, ("Olmo", "Mora"))
    revised, = (seq for seq in results if seq is not None)
    other = record(key, event, **documentary)
    current, documentary = quality(key, [number, number])[number]
    check.assertEqual((current["skill"], current["sequence"], current["score"]), ("costes", revised, Decimal("4.5")))
    check.assertEqual((documentary["skill"], documentary["sequence"], documentary["score"]),
                      ("document_review", other, Decimal("4.6")))
    check.assertEqual([h["sequence"] for h in current["history"]], [pending, first.sequence])
    for historical in current["history"]:
        for field in ("skill", "label", "version", "edition", "answer"):
            check.assertEqual(historical[field], grade[field])
    check.assertEqual(documentary["history"], [])
    for historical, before in zip(current["history"], (None, 5), strict=True):
        change, = historical["changes"]
        check.assertEqual((change["key"], change["before"]["grade"], change["after"]["grade"]),
                          ("utility", before, 4))
    check.assertEqual(current["history"][1]["total"], Decimal("4.70"))
    missing, cited = current["history"]
    check.assertIsNone(missing["shift"])
    check.assertNotIn("delta", missing["changes"][0])
    check.assertEqual(cited["shift"]["net"], Decimal("-0.25"))
    check.assertEqual(cited["changes"][0]["delta"], Decimal("-0.25"))
    check.assertNotIn("shift", current)
    check.assertNotIn("shift", documentary)
    check.assertEqual(current["total"], Decimal("4.45"))
    check.assertEqual(documentary["total"], Decimal(395) / 85)
    # La revisión documental es posterior al corte: la edición solo citó costes.
    later_impact = impact(project, receipt)
    frozen = check_cited(later_impact, article["edition"], number, first.sequence, revised, Decimal("-0.25"))
    check.assertEqual([c["key"] for c in frozen["changes"]], ["utility"])
    selected, = (c for c in later_impact["selected"] if c["number"] == number)
    check.assertEqual(selected["quality"], [current, documentary])
    check.assertEqual(impact(project, receipt, until=base["cited"]), original)
    check.assertNotEqual(rows.get(sequence=other).data["manifest_sha256"], first.data["manifest_sha256"])
    # Releer cortes antiguos cuando ya están registradas las cuatro evaluaciones.
    at_pending, = quality(key, [number, number], until=pending)[number]
    prior, = at_pending["history"]
    check.assertEqual((at_pending["sequence"], at_pending["score"], prior["sequence"], prior["shift"]),
                      (pending, None, first.sequence, None))
    change, = prior["changes"]
    check.assertEqual((change["before"]["grade"], change["after"]["grade"]), (5, None))
    for field in ("edition", "source", "reason", "version", "answer", "instant", "skill"):
        check.assertEqual(prior[field], cited[field])
    check.assertEqual(quality(key, [number], until=revised)[number], [current])
    check.assertEqual(quality(key, [number, number], until=other)[number], [current, documentary])
    from django.template.loader import render_to_string
    from django.utils.translation import override
    for lang in ("es", "en"):
        with override(lang):
            page = render_to_string("portal/desglose.html", dict(
                tracking=dict(project_id=key, question_id="P30"), review=prior, current_grade=at_pending))
            check.assertIn(f'href="#evaluacion-{pending}"', page)
            check.assertNotIn(f'#evaluacion-{revised}', page)
            check.assertNotIn("net-change", page)
    check.assertEqual(rows.filter(kind=KIND).count(), 4)
    check.assertEqual(dictamen.state(key, event), state)
    before = rows.last().sequence
    if capture:
        capture("skills", url)
    for locale in ("es", "en"):
        check_direct(link, first.sequence, revised, locale)
        check_citation(link, url, first.sequence, pending, revised, other, locale)
        page = browser.get(link, HTTP_ACCEPT_LANGUAGE=locale).content.decode()
        check_share(parse_html(page), link, locale)
        frozen = browser.get(url, HTTP_ACCEPT_LANGUAGE=locale).content.decode()
        note = "4,7 sobre 5" if locale == "es" else "4.7 out of 5"
        check.assertIn(note, frozen)
        check.assertIn(f'{link}#evaluacion-{first.sequence}', frozen)
        check.assertNotIn(f'#evaluacion-{revised}', frozen)
        check.assertIn("No aplica" if locale == "es" else "Not applicable", page)
        check.assertIn("suman el 85 %" if locale == "es" else "add up to 85%", page)
        check.assertIn("Revisión documental" if locale == "es" else "Document review", page)
        check.assertEqual(page.count(note), 1)
        costs, documents = page.split(f'id="evaluacion-{other}"', 1)
        active, past = costs.split("Evaluaciones anteriores" if locale == "es" else "Previous evaluations", 1)
        check.assertIn("4,5 sobre 5" if locale == "es" else "4.5 out of 5", active)
        check.assertIn("4,6 sobre 5" if locale == "es" else "4.6 out of 5", documents)
        check.assertIn(note, past)
        check.assertIn("Pendiente de evaluación" if locale == "es" else "Awaiting evaluation", past)
        for sequence in (first.sequence, pending, revised, other):
            check.assertEqual(page.count(f'id="evaluacion-{sequence}"'), 1)
        for private in ("Olmo", "Mora", "Nilo", "author_operator", "manifest_sha256", "L403", "sesion-privada"):
            check.assertNotIn(private, page + frozen)
    check.assertEqual(rows.last().sequence, before)
    check.assertEqual(rows.filter(kind=KIND).count(), 4)
    print("4,7 sobre 5 · 2 competencias · 4 revisiones · 1 aporte")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    arithmetic()
    calculations()
    repeated_references()
    _, user = administrator()
    exercise(user)
