"""T048. Infraestructura y actividad de ensayo con cifras inventadas y sin proveedor."""
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.test.html import parse_html

from pruebas.actividad_panel import (
    board, check_average, check_calls, check_chart, check_day_error, check_history_and_present,
    check_milestone_error, check_operational, check_panel_rotation, check_progress_moment, check_selection,
    check_version_times, check_window_alignment, correct_period, counts, figures, instants, links, metric,
    one, valid_board,
)
from pruebas.idioma_case import elements, language_destination, switch_language
from pruebas.portal_case import activation_tab, administrator, check, client, setup, submit
from pruebas.revision_aportes_case import reserve
from pruebas.validacion_aportes_case import draft


def sample(project, admin, *, reading_id="consumo-01", **changes):
    from servidor.administracion.observatorio import record_sample, overview

    rent = dict(ref="sala-01", category="hosting", cents=950, basis="Alojamiento atribuido al proyecto")
    share = dict(ref="sala-02", category="shared", cents=250, basis="Una cuarta parte de la cuota común")
    options = dict(start=project.activated_at, source="Inventario ficticio F-17", complete=True,
                   storage=dict(quota_mib=10000, used_mib=8000, own_mib=3200, growth_mib_day=100),
                   charges=[rent, share, rent.copy()])
    number = record_sample(project.pk, user=admin, reading_id=reading_id, **(options | changes))
    return overview(project.pk, user=admin, until=number)


def console(project, admin):
    stats = sample(project, admin)
    reading = stats["resources"]
    space = reading["space"]
    print("La Horda · Panel administrativo de ejemplo · Infraestructura ficticia")
    print(f"  Preguntas del proyecto · {stats['questions']} en total · {stats['atomic']} de tipo atómico")
    print(f"  Espacio compartido · {space['used']} de {space['quota']} MiB · {space['percent']} %")
    print(f"  Aviso · {space['available']} MiB disponibles · crecimiento de {space['growth']} MiB/día")
    print(f"  Gasto del periodo · {reading['amount']:.2f} €".replace(".", ","))
    for line in reading["lines"]:
        print(f"    {line['label']} · {line['euros']:.2f} €".replace(".", ","))
    if reading["average"] is None:
        print("  Promedio pendiente de cálculo")
        if "confirmed" in reading["missing"]:
            print("    No hay preguntas confirmadas vigentes en este periodo")
        if "charges" in reading["missing"]:
            print("    Faltan gastos por registrar")
    else:
        print(f"  Coste por pregunta confirmada · {reading['average']:.2f} €".replace(".", ","))


def check_reconfirmation(project, admin, first, renewed):
    """11.4. Un nuevo cierre no desplaza la primera confirmación de periodo."""
    from servidor.administracion.observatorio import overview

    change = overview(project.pk, user=admin, since=renewed - 1, until=renewed)
    check.assertEqual(change["comparison"]["closed"], ["P30"])
    net = overview(project.pk, user=admin, since=first.sequence, until=renewed)
    check.assertEqual([point[2] for point in net["evolution"]], [1, 0, 1])
    check.assertEqual(net["comparison"]["closed"], [])
    check.assertEqual(net["comparison"]["reopened"], [])
    period = sample(project, admin, reading_id="solo-reconfirmacion",
                    start=first.occurred_at + timedelta(microseconds=1))
    check.assertEqual(period["confirmed"], 1)
    check.assertEqual(period["resources"]["confirmed"], [])
    check.assertEqual(period["resources"]["amount"], 12)
    check.assertIsNone(period["resources"]["average"])
    both = sample(project, admin, reading_id="ambos-cierres", start=first.occurred_at)
    check.assertEqual(both["resources"]["confirmed"], ["P30"])
    check.assertEqual(both["resources"]["average"], Decimal("12.00"))


def approve_quote(project, uses=("P23", "P31")):
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    key = project.pk
    guest = client()
    nodes = snapshot(key).nodes
    url = f"/p/{key}/ayuda/H04/{nodes['P17']['event_id']}/"
    data = draft(guest.get(url))
    excerpts = ("Campus, 15 de enero de 2030.", "30 EUR por turno completo de dos horas con limpieza.")
    data.update(citation="https://campus.example.org/cotizacion-2030.pdf", passage=" ".join(excerpts),
                answer_origin="Campus", answer_validity="2030", answer_issued_on="2030-01-15",
                answer_amount="30", answer_currency="EUR", answer_billing_unit="shift", answer_duration="2",
                answer_billing_rule="Se paga el turno completo.", answer_services="Limpieza")
    check.assertEqual(submit(guest, url, data).status_code, 302)
    answer = timeline(key).get(kind="help.response", data__request_id="H04")
    task = ayuda.requests(key)["H04"]["validations"][answer.sequence]
    who = reserve(key, task, "Iris")
    return ayuda.verify(key, "H04", **who, response_sequence=answer.sequence, accepted=True,
                        reason="Duración y cotización verificadas.", excerpts=excerpts, consumers=list(uses),
                        targets={q: nodes[q]["event_id"] for q in uses})


def check_period(section, expected, locale="es"):
    """El panel muestra exactamente las cifras calculadas para su propio periodo."""
    change = expected["comparison"]
    check.assertIn(f"#{change['since']} → #{expected['cut']}", section)
    chart, = elements(section, "svg", **{"class": "obs-chart"})
    if locale == "en":
        title = (f"Atomic questions change from {change['atomic']} to {expected['atomic']} "
                 f"and confirmed questions from {change['confirmed']} to {expected['confirmed']}.")
    else:
        title = (f"pasan de {change['atomic']} a {expected['atomic']} y las confirmadas de "
                 f"{change['confirmed']} a {expected['confirmed']}.")
    check.assertIn(title, chart)
    data, = elements(section, "details", **{"class": "obs-data"})
    body, = elements(data, "tbody")
    check.assertEqual([[cell.children[0] for cell in row.children] for row in elements(body, "tr")],
                      [[f"#{n}", str(a), str(c)] for n, a, c in expected["evolution"]])
    for name in ("added", "removed", "closed", "reopened"):
        item, = elements(section, id="scope-" + name)
        value, = elements(item, "dd")
        total = len(change[name])
        check.assertEqual(value.children, [f"+{total}" if name == "added" and total else str(total)])


def check_usage(cause, locale, allowed, total, *, key=None):
    status, = elements(cause, "strong", **{"class": "obs-good"})
    if locale == "es":
        label = "uso autorizado" if total == 1 else "usos autorizados"
        message = f"Respuesta validada · {allowed} de {total} {label}"
    else:
        label = "use authorized" if total == 1 else "uses authorized"
        message = f"Response validated · {allowed} of {total} {label}"
    check.assertEqual(status.children, [f"{key} · {message}" if key else message])
    branches = [dict(item.attributes)["data-question"] for item in elements(cause, "section")]
    check.assertEqual(len(branches), total)
    check.assertEqual(len(set(branches)), total)
    label = "Uso autorizado" if locale == "es" else "Use authorized"
    check.assertEqual(sum(label in str(branch) for branch in elements(cause, "section")), allowed)


def check_usage_versions(project, browser, admin):
    """Contar en cada corte los destinos que se detallan, incluidas ampliaciones y reaperturas."""
    from django.contrib.auth import get_user_model
    from servidor.investigacion import ayuda
    from servidor.investigacion.grafo import depend, merge, reopen, snapshot
    from servidor.investigacion.history import record_version

    key = project.pk
    reviewer = get_user_model().objects.create_superuser(username="revisora-usos")
    nodes = snapshot(key).nodes
    call = ayuda.request_help(key, nodes["P30"]["event_id"], request_id="H05", actor_id="Vega", category="datos",
                              attempts="Catálogo", need="Descuento anual", action="Consultar", responsible="Equipo")
    scope = dict(expected=call.sequence, request_uid=str(call.pk))
    answer = ayuda.respond_private(key, "H05", user=admin, **scope, token=str(uuid4()),
                                  response="El descuento de ensayo es del 5 %.")
    scope.update(user=reviewer, response_uid=str(answer.pk), response_sequence=answer.sequence)
    review = ayuda.verify(key, "H05", **scope, accepted=True, consumers=[], reason="Descuento comprobado.",
                          excerpts=("descuento de ensayo", "5 %"))
    first = ayuda.extend_private(key, "H05", **scope, consumers=["P31"], reason="Solo para comparar.")
    new = record_version(project_id=key, question_id="P31", event_id=uuid4().hex, version=2,
                         text="¿Qué opciones hay en verano?", author_id="Sol", origin="Ensayo",
                         reason="Cambio de temporada", rule_id="muestra", rule_version=1)
    changed = reopen(key, user=admin, previous_event=nodes["P31"]["event_id"], event_id=new.pk,
                     reason="Cambio de temporada")
    again = ayuda.extend_private(key, "H05", **scope, consumers=["P31"], targets={"P31": new.pk},
                                 reason="Descuento vigente en verano.")
    depend(key, consumer="P23", prerequisite="P30", actor_id="Vega", reason="Aplicar también al coste anual")
    before_merge = snapshot(key).cut
    merge(key, duplicate="P23", target="P31", actor_id="Vega", reason="Unificar los cálculos.")
    # P31 conserva el descuento de su versión nueva. No hereda la cotización
    # de la antigua P31 ni la de P23. Los cortes anteriores conservan ambos destinos.
    for cut, discount, quote in (
        (review.sequence, (0, 1), (2, 2)), (first.sequence, (1, 1), (2, 2)),
        (changed.sequence, (0, 1), (1, 2)), (again.sequence, (1, 1), (1, 2)),
        (before_merge, (1, 2), (1, 2)), (None, (1, 1), (0, 1)),
    ):
        for locale in ("es", "en"):
            page = browser.get(f"/gestion/p/{key}/", {"hasta": cut} if cut else {}, HTTP_ACCEPT_LANGUAGE=locale)
            _, section = valid_board(page, locale)
            check_usage(one(section, "causa-P30"), locale, *discount)
            check_usage(one(section, "causa-P17"), locale, *quote)


def check_campus(project, browser, admin):
    """Dos cortes de una misma respuesta, con perfiles independientes y una rama aún en espera."""
    from pruebas.navigation_case import check_moment_link
    from servidor.administracion.estado import preview
    from servidor.administracion.observatorio import overview
    from servidor.investigacion import ayuda
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import depend, snapshot

    key = project.pk
    url = f"/gestion/p/{key}/"
    rows = timeline(key)
    early = rows.last().sequence
    check.assertEqual(early, 46)
    with check.assertRaisesRegex(ValueError, "ciclo"):
        depend(key, consumer="P17", prerequisite="P23", actor_id="Vega", reason="Ciclo de ensayo")
    check.assertEqual(rows.last().sequence, early)
    before = overview(key, user=admin, since=0)
    check.assertEqual(before["evolution"], [(0, 0, 0), (20, 1, 0), (25, 2, 0), (30, 3, 0),
                                           (35, 4, 0), (46, 4, 0)])
    check.assertEqual(len(snapshot(key, until=9).nodes), 1)
    check.assertEqual(len(snapshot(key, until=10).nodes), 5)
    for uses in ((), ("P23",)):
        with transaction.atomic():
            partial = approve_quote(project, uses=uses)
            reading = overview(key, user=admin, until=partial.sequence)["operational"]
            leaves = {leaf["question"]: leaf for leaf in reading["leaves"]}
            check.assertEqual(leaves["P23"]["authorization"], len(uses))
            check.assertEqual(leaves["P23"]["awaiting"], [] if uses else ["P17"])
            check.assertEqual(leaves["P31"]["state"], "espera_autorizacion")
            check.assertEqual(leaves["P31"]["awaiting"], ["P17"])
            check.assertEqual(leaves["P31"]["authorization"], 0)
            check.assertEqual(reading["counts"]["espera_autorizacion"], 2 - len(uses))
            for locale in ("es", "en"):
                page = browser.get(url, {"hasta": partial.sequence}, HTTP_ACCEPT_LANGUAGE=locale)
                doc, section = valid_board(page, locale)
                cause = one(section, "causa-P17")
                check_usage(cause, locale, len(uses), 2)
                current = one(doc, "ayuda-H04")
                check.assertIn("Estado actual" if locale == "es" else "Current status", str(current))
                annual, alternatives = elements(cause, "section")
                waiting = "Falta autorizar" if locale == "es" else "This use still needs approval"
                ready = "Puede avanzar" if locale == "es" else "Can proceed"
                check.assertIn(ready if uses else waiting, annual)
                check.assertIn(waiting, alternatives)
                check.assertIn("P30", str(alternatives))
            transaction.set_rollback(True)
    review = approve_quote(project)
    end = review.sequence
    check.assertEqual(end, 49)
    # La vista 18 conserva los dos destinos. La etiqueta de validación
    # solo corresponde al corte en que ya se registró el dictamen.
    from servidor.administracion.actividad import milestones
    from django.utils.translation import gettext

    cases = ayuda.requests(key).values()
    for cut, label in ((early, "Movimiento"), (end, "Respuesta validada")):
        picker = milestones(project, 0, cut, cases)
        mark = next(row for row in picker["marks"] if row["number"] == end)
        check.assertEqual(mark["label"], gettext(label))
        check.assertEqual("ref" in mark, cut == end)
        check.assertEqual(picker["switch"], dict(key="H04", before=early, after=end))
    with transaction.atomic():
        check_usage_versions(project, browser, admin)
        transaction.set_rollback(True)
    ordered = dict(desde=early, hasta=end)
    doc, section = board(browser.get(url, ordered, HTTP_ACCEPT_LANGUAGE="en").content.decode())
    check_selection(doc, section, ordered)
    counts(section, (5, 0, 1, 0))
    params = dict(desde=end, hasta=early, consumo="semana")
    saved = browser.session.get("activity_periods")
    reversed_page = browser.get(url, params, HTTP_ACCEPT_LANGUAGE="en")
    check.assertEqual((reversed_page.status_code, reversed_page.headers["Content-Language"]), (200, "en"))
    check.assertIn("no-store", reversed_page.headers["Cache-Control"])
    doc = check_milestone_error(reversed_page.content.decode(), params, "en")
    for locale in ("es", "en", "es"):
        doc = check_milestone_error(switch_language(browser, doc, locale), params, locale)
        check.assertEqual(browser.session.get("activity_periods"), saved)
    check.assertEqual(rows.last().sequence, end)
    check.assertEqual(client().get(url, params).status_code, 403)
    fixed, section, query = correct_period(browser, url, doc, "obs-milestones", dict(desde=early, hasta=end), "es")
    check.assertEqual(query, dict(desde=str(early), hasta=str(end), consumo="semana"))
    check_selection(fixed, section, query)
    check_period(section, overview(key, user=admin, since=early, until=end))
    check_history_and_present(browser, url, section, "es", "semana")
    # Otra pestaña conservaba el formulario traducido. Cambiar solo el inicio mantiene el final 46.
    fixed, section, _ = correct_period(browser, url, doc, "obs-milestones", dict(desde=35), "es")
    check_selection(fixed, section, dict(desde=35, hasta=early, consumo="semana"))
    counts(section, (5, 0, 2, 1))
    check.assertEqual(rows.last().sequence, end)
    for query in (f"desde={end}&hasta={early}&consumo=otro", f"desde={end}&hasta={early}&hasta=47",
                  f"desde={end}&hasta={early}&fecha_desde=2030-01-01&fecha_hasta=2030-01-01",
                  f"desde=99999&hasta={early}", f"desde={end}&hasta=abc"):
        check.assertEqual(browser.get(url + "?" + query).status_code, 404)
    for edge in (0, early, end):
        same = dict(desde=edge, hasta=edge)
        doc, section = valid_board(browser.get(url, same), "es")
        check_selection(doc, section, same)
        check_period(section, overview(key, user=admin, since=edge, until=edge))
        if edge == early:
            counts(section, (5, 0, 2, 1))
    check.assertEqual(overview(key, user=admin, since=0, until=early), before)
    after = overview(key, user=admin, since=early)
    check.assertEqual(after["evolution"], [(early, 4, 0), (end, 4, 0)])
    check.assertEqual(after["requests"], [])
    check.assertEqual(after["blocked"], [dict(question="P31", missing=["P30"])])
    check.assertTrue(ayuda.availability(key)["P23"]["ready"])
    check.assertTrue(ayuda.availability(key)["P30"]["ready"])
    for n, expected in ((0, (0, 0, 0, 0)), (35, (5, 0, 0, 0)), (38, (5, 0, 2, 0)), (39, (5, 0, 2, 1))):
        _, section = board(browser.get(url, {"hasta": n}).content.decode())
        counts(section, expected)
        if n == 0:
            check.assertFalse(any("?pregunta=" in link for link in links(section)))
            check.assertTrue(any(elements(section, id="momento-publico")))
    for cut in (early, end):
        since = 0 if cut == early else early
        params = dict(desde=since, hasta=cut, consumo="mes")
        doc, section = board(browser.get(url, params).content.decode())
        for locale in ("es", "en"):
            destination = check_selection(doc, section, params)
            counts(section, (5, 0, 2, 1) if cut == early else (5, 0, 1, 0))
            check.assertFalse(any(elements(section, id="momento-publico")))
            for ref in ("P31 → P17", "P31 → P30"):
                check.assertIn(ref, section)
            home, = elements(doc, **{"class": "obs-links"})
            check.assertEqual(parse_qs(urlsplit(links(home)[0]).query)["corte"], [str(cut)])
            present, = elements(section, "a", id="obs-present")
            check.assertEqual(dict(present.attributes)["href"], url + "?consumo=mes#observatorio")
            switch, = elements(section, "nav", **{"class": "obs-switch"})
            check.assertEqual(links(switch), ["?desde=0&hasta=46&consumo=mes#observatorio",
                                             "?desde=46&hasta=49&consumo=mes#observatorio"])
            check.assertTrue(any(elements(switch, "a", **{"aria-current": "page"})))
            cause, = elements(section, "article", id="causa-P17")
            check.assertIn("H04", str(cause))
            annual, alternatives = elements(cause, "section")
            check.assertIn("Estimar el coste anual" if locale == "es" else "Estimate the annual cost", annual)
            check.assertIn("Comparar alternativas" if locale == "es" else "Compare alternatives", alternatives)
            check.assertIn("Verificar los descuentos" if locale == "es" else "Check the discounts", alternatives)
            check.assertNotIn("P30", str(annual))
            check.assertIn("P30", str(alternatives))
            if cut == early:
                check.assertFalse(any(elements(cause, "strong", **{"class": "obs-good"})))
                check.assertIn("Podría avanzar" if locale == "es" else "Could proceed", annual)
                request, = [link for link in links(cause) if link.endswith("#solicitud-H04")]
                public = parse_html(client().get(request).content.decode())
                check.assertTrue(any(elements(public, id="solicitud-H04")))
            else:
                check_usage(cause, locale, 2, 2)
                check.assertIn("Puede avanzar" if locale == "es" else "Can proceed", annual)
                check.assertIn("En espera" if locale == "es" else "Waiting", alternatives)
            for q, branch, status in (("P23", annual, "blocked" if cut == early else "working"),
                                      ("P31", alternatives, "blocked")):
                href = links(branch)[0]
                check_moment_link(client(), href, q, cut, locale, status)
            # Solo la sesión gestora recupera el periodo, incluso al cambiar de idioma en la ficha.
            question = parse_html(browser.get(links(annual)[0]).content.decode())
            check.assertIn(destination + "#observatorio", links(question))
            other = "en" if locale == "es" else "es"
            translated = parse_html(switch_language(browser, question, other))
            check.assertIn(destination + "#observatorio", links(translated))
            doc, section = board(switch_language(browser, doc, other))
        check_selection(doc, section, params)

    selected = dict(desde=35, hasta=48, consumo="dia")
    doc, section = board(browser.get(url, selected).content.decode())
    check_selection(doc, section, selected)
    notice, = elements(section, id="momento-publico")
    check.assertIn("#48", notice)
    check.assertIn("#47", notice)
    for href in set(links(section)):
        if "pregunta=" in href:
            check.assertEqual(parse_qs(urlsplit(href).query)["corte"], ["47"])
            check.assertEqual(client().get(href).status_code, 200)
    day = review.occurred_at.date().isoformat()
    days = dict(fecha_desde=day, fecha_hasta=day, consumo="dia")
    doc, section = board(browser.get(url, days).content.decode())
    for other in ("en", "es"):
        for field in ("fecha_desde", "fecha_hasta"):
            check.assertTrue(any(elements(section, "input", name=field, value=day)))
        check.assertTrue(any(elements(section, "input", name="hasta", value=str(end), checked=None)))
        check.assertEqual(parse_qs(urlsplit(language_destination(doc)).query), {k: [v] for k, v in days.items()})
        doc, section = board(switch_language(browser, doc, other))
    eve = (review.occurred_at.date() - timedelta(days=1)).isoformat()
    saved = browser.session.get("activity_periods")
    inverted = dict(fecha_desde=day, fecha_hasta=eve, consumo="dia")
    page = browser.get(url, inverted)
    check.assertEqual(page.status_code, 200)
    check.assertIn("no-store", page.headers["Cache-Control"])
    locale = page.headers["Content-Language"]
    doc = check_day_error(page.content.decode(), inverted, locale)
    other = "en" if locale == "es" else "es"
    far = dict(fecha_desde="2030-02-01", fecha_hasta="2030-01-01")
    inverted_query = urlencode(far)
    far_doc = check_day_error(browser.get(url, far).content.decode(), far, locale)
    far_doc = check_day_error(switch_language(browser, far_doc, other), far, other)
    far_doc = check_day_error(switch_language(browser, far_doc, locale), far, locale)
    check.assertEqual(browser.session.get("activity_periods"), saved)
    _, _, query = correct_period(browser, url, far_doc, "period", dict(fecha_desde=far["fecha_hasta"]), locale)
    check.assertEqual(query, dict(fecha_desde="2030-01-01", fecha_hasta="2030-01-01"))
    saved = browser.session.get("activity_periods")
    for lang in (other, locale, other):
        doc = check_day_error(switch_language(browser, doc, lang), inverted, lang)
        check.assertEqual(browser.session.get("activity_periods"), saved)
    check.assertEqual(client().get(url, inverted).status_code, 403)
    fixed, section, query = correct_period(browser, url, doc, "period", dict(fecha_desde=eve, fecha_hasta=day), other)
    check.assertEqual(query, dict(fecha_desde=eve, fecha_hasta=day, consumo="dia"))
    for field, value in (("fecha_desde", eve), ("fecha_hasta", day)):
        check.assertTrue(any(elements(section, "input", type="date", name=field, value=value)))
    check.assertTrue(any(elements(section, "input", name="hasta", value=str(end), checked=None)))
    check_history_and_present(browser, url, section, other, "dia")
    check.assertEqual(rows.last().sequence, end)
    for invalid in ("fecha_desde=2026-02-30&fecha_hasta=2026-02-30", "fecha_desde=2000-01-01",
                    "fecha_hasta=2030-01-01", "fecha_desde=2030-2-01&fecha_hasta=2030-01-01",
                    "fecha_desde=2030-02-01&fecha_hasta=0000-01-01",
                    f"fecha_desde={day}&fecha_hasta={day}&desde=1"):
        check.assertEqual(browser.get(url + "?" + invalid).status_code, 404, invalid)
    # El orden invertido solo se puede corregir si el resto de la consulta es válido.
    for extra in ("desde=1", "hasta=46", "hasta=", "consumo=otro", "consumo=dia&consumo=dia",
                  "fecha_desde=2030-02-01", "fecha_hasta=2030-01-02"):
        check.assertEqual(browser.get(url + "?" + inverted_query + "&" + extra).status_code, 404, extra)
    # Otra solicitud en el origen no deja usar un permiso anterior para anunciar un avance.
    for uid in ("H996", "H997"):
        ayuda.request_help(key, snapshot(key).nodes["P17"]["event_id"], request_id=uid, actor_id="Vega",
                           category="datos", attempts="Anexo", need="Comprobar otra condición " + uid,
                           responsible="Equipo", action="Consultar el registro")
    multiple = overview(key, user=admin, since=end)
    group = next(g for g in multiple["causes"] if g["origin"] == "P17")
    check.assertEqual(multiple["requests"], ["H996", "H997"])
    check.assertEqual(sorted(call["key"] for call in group["pending"]), multiple["requests"])
    check.assertEqual(group["branches"][0]["remaining"], ["P17"])
    for locale in ("es", "en"):
        current = activation_tab(browser, locale).get(url)
        _, section = valid_board(current, locale)
        check_calls(section, 2)
        cause = one(section, "causa-P17")
        check.assertTrue(any(elements(cause, "strong", **{"class": "obs-alert"})))
        check_usage(cause, locale, 2, 2, key="H04")
        for branch in elements(cause, "section"):
            check.assertIn("En espera" if locale == "es" else "Waiting", str(branch))
            check.assertNotIn("Insumo disponible" if locale == "es" else "Input available", str(branch))
    correction = browser.get(url, far)
    check.assertEqual(correction.status_code, 200)
    check.assertNotIn("H997", correction.content.decode())
    doc, section = board(browser.get(url, selected).content.decode())
    check.assertNotIn("H997", str(section))
    case, = elements(doc, id="ayuda-H997")
    form = next(f for f in elements(case, "form") if any(elements(f, "button", value="answer")))
    fields = {dict(field.attributes)["name"]: dict(field.attributes)["value"]
              for field in elements(form, "input", type="hidden")}
    fields.update(action="answer", response="Condición ficticia")
    endpoint = dict(form.attributes)["action"]
    previous = rows.last().sequence
    for inverted in ("?desde=49&hasta=46", "?" + inverted_query):
        check.assertEqual(submit(browser, urlsplit(endpoint).path + inverted, fields).status_code, 404)
        check.assertEqual(rows.last().sequence, previous)
    response = submit(browser, endpoint, fields)
    check.assertEqual((response.status_code, response.url), (302, language_destination(doc) + "#ayuda-H997"))
    pauses, = elements(doc, id="pauses")
    action, = elements(pauses, "form")
    path = dict(action.attributes)["action"]
    plan = preview(key, user=admin)
    pause = dict(action="pause", sequence=plan["sequence"], fingerprint=plan["fingerprint"], reason="Ensayo")
    for invalid in ("hasta=99999", "desde=10&hasta=4", "desde=49&hasta=46", "consumo=otro", inverted_query):
        check.assertEqual(submit(browser, url + "?" + invalid, pause).status_code, 404)
        check.assertEqual(rows.last().sequence, plan["sequence"])
    check.assertEqual(path, language_destination(doc) + "#pauses")
    check.assertEqual(submit(browser, path, pause).url, path)
    paused = overview(key, user=admin)["operational"]
    check.assertTrue(paused["paused"])
    check.assertEqual(paused["counts"]["pausa"], len(paused["leaves"]))
    check.assertTrue(all(leaf["state"] == "pausa" and leaf["paused"] for leaf in paused["leaves"]))
    check.assertFalse(overview(key, user=admin, until=early)["operational"]["paused"])
    from pruebas.pause_case import expired_notice_fields, pause_form
    last = rows.last()
    rejected = submit(browser, path, pause)
    check.assertEqual(rejected.status_code, 409)
    # Al repetir la pausa, el selector traduce solo el aviso. La reanudación tiene otro formulario.
    doc, section = board(rejected.content.decode())
    check_selection(doc, section, selected, pause_path=path)
    original = rejected["Content-Language"]
    other = "en" if original == "es" else "es"
    fields = expired_notice_fields(doc, path, other)
    translated = browser.post(path, dict(fields, language=other))
    check.assertEqual((translated.status_code, translated["Content-Language"]), (409, other))
    doc, section = board(translated.content.decode())
    check_selection(doc, section, selected, pause_path=path)
    expired_notice_fields(doc, path, original)
    check.assertTrue(any(elements(section, id="bloqueo-H04")))
    check.assertFalse(any(elements(one(section, "causa-P17"), "strong", **{"class": "obs-good"})))
    alert, = elements(one(doc, "pauses"), role="alert")
    check.assertIn("El proyecto ya está en pausa." if other == "es" else "The project is already paused.", alert)
    current = pause_form(translated)
    check.assertEqual((current["action"], current["reason"]), ("resume", ""))
    check.assertEqual(rows.last(), last)


def check_day_limits(browser, url, last):
    """Corregir solo uno de los extremos sin salir del calendario representable."""
    inverted = dict(fecha_desde=date.max.isoformat(), fecha_hasta=date.min.isoformat(), consumo="semana")
    for locale, day, cut in (("es", date.min, 0), ("en", date.max, last)):
        saved = browser.session.get("activity_periods")
        page = browser.get(url, inverted)
        check.assertEqual(page.status_code, 200)
        active = page.headers["Content-Language"]
        doc = check_day_error(page.content.decode(), inverted, active)
        if active != locale:
            doc = check_day_error(switch_language(browser, doc, locale), inverted, locale)
        check.assertEqual(browser.session.get("activity_periods"), saved)
        fixes = dict(fecha_desde=day.isoformat(), fecha_hasta=day.isoformat())
        fixed, section, query = correct_period(browser, url, doc, "period", fixes, locale)
        check.assertEqual(query, dict(fixes, consumo="semana"))
        check.assertIn(f"#{cut} → #{cut}", section)
        check.assertEqual(instants(one(fixed, "cost-periods"))[:2],
                          [datetime.combine(day, time.min, UTC), datetime.combine(day, time.max, UTC)])


def check_days(project, other, browser, admin):
    """El primer día de marzo incluye ambos límites UTC, también al empezar en febrero."""
    from django.db import connection
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import snapshot

    last = timeline(project.pk).last()
    event = snapshot(project.pk).nodes["P23"]["event_id"]
    url = f"/gestion/p/{project.pk}/"
    check_day_limits(browser, url, last.sequence)
    first = datetime(last.occurred_at.year + 1, 3, 1, tzinfo=UTC)
    day = first.date()
    next_day = first + timedelta(days=1)
    ms, us = timedelta(milliseconds=1), timedelta(microseconds=1)
    # Conservar la precisión habitual de SQLite y probar también el último microsegundo.
    stamps = (first - ms, first - us, first, next_day - ms, next_day - us, next_day)
    for index, at in enumerate(stamps, 1):
        # El reloj de prueba solo alcanza la conexión de esta escritura.
        try:
            with editing(project.pk) as locked:
                stamp = at.strftime("%Y-%m-%d %H:%M:%S.%f")
                if at.microsecond % 1000 == 0:
                    stamp = stamp[:-3]
                connection.connection.create_function("strftime", -1, lambda fmt, when: stamp)
                append(locked, event, kind="trial.translation", actor_id="ensayo",
                       reason="Cambio de día",
                       data=dict(original="es", language="en", text=f"Annual cost trial {index}"))
        finally:
            connection.close()
    tabs = []
    for offset, since in ((0, last.sequence + 2), (1, last.sequence)):
        params = dict(fecha_desde=(day - timedelta(days=offset)).isoformat(),
                      fecha_hasta=day.isoformat(), consumo="semana")
        doc, section = board(browser.get(url, params, HTTP_ACCEPT_LANGUAGE="en").content.decode())
        # Los instantes de los movimientos no sustituyen los días completos seleccionados.
        periods = one(doc, "cost-periods")
        check.assertEqual(instants(periods)[:2], [first - timedelta(days=offset), next_day - us])
        check.assertIn("The periods do not match.", one(doc, "cost-mismatch"))
        for name, n in (("desde", since), ("hasta", last.sequence + 5)):
            check.assertTrue(any(elements(section, "input", name=name, value=str(n), checked=None)))
        check.assertIn("Annual cost trial 5", str(section))
        check.assertNotIn("Annual cost trial 6", str(section))
        href = next(h for h in links(section) if "pregunta=P23" in h)
        public_query = parse_qs(urlsplit(href).query)
        check.assertEqual(public_query["corte"], [str(last.sequence + 5)])
        check.assertTrue(public_query.keys().isdisjoint(params))
        tabs.append((href, language_destination(doc) + "#observatorio"))
    quiet = (day + timedelta(days=2)).isoformat()
    doc, section = valid_board(browser.get(url, dict(fecha_desde=quiet, fecha_hasta=quiet),
                                           HTTP_ACCEPT_LANGUAGE="en"), "en")
    for name in ("desde", "hasta"):
        check.assertTrue(any(elements(section, "input", name=name, value=str(last.sequence + 6), checked=None)))
    check.assertEqual(instants(one(doc, "cost-periods"))[:2],
                      [first + timedelta(days=2), next_day + timedelta(days=2) - us])
    check.assertEqual(timeline(project.pk).last().sequence, last.sequence + 6)
    separate = client()
    separate.force_login(admin)
    for href, panel in reversed(tabs):
        check.assertIn(panel, links(parse_html(browser.get(href).content.decode())))
        check.assertEqual(browser.get(panel).status_code, 200)
        check.assertNotIn(panel, links(parse_html(separate.get(href).content.decode())))
        other_href = href.replace(project.pk, other.pk)
        # La referencia de retorno solo sirve en el proyecto que la creó.
        other_href = other_href.replace(f"corte={last.sequence + 5}", "corte=35")
        page = browser.get(other_href)
        check.assertEqual(page.status_code, 200)
        check.assertNotIn(panel, links(parse_html(page.content.decode())))


def check_measurements(project, other, admin, browser, initial):
    """Serie privada, reintentos y cortes inclusivos con una sonda ficticia."""
    from django.contrib.auth import get_user_model
    from servidor.administracion.observatorio import overview
    from servidor.investigacion.acciones import timeline

    url = f"/gestion/p/{project.pk}/"
    records = timeline(project.pk).filter(kind="admin.resources")
    last = records.last()
    check.assertNotIn("cpu_percent", last.data)
    check.assertNotIn("ram_mib", last.data)
    for changes in (dict(cpu_percent=-1), dict(cpu_percent=101), dict(cpu_percent=False),
                    dict(ram_mib=True), dict(ram_mib=-1), dict(ram_mib=1.5), dict(ram_mib=2**53)):
        with check.assertRaises(ValueError):
            sample(project, admin, reading_id="inválida", **changes)
    check.assertEqual(records.last(), last)
    options = dict(reading_id="servidor", start=last.occurred_at, source="Sonda S-81", cpu_percent=0,
                   storage=dict(quota_mib=1000, used_mib=0, growth_mib_day=0))
    zero = sample(project, admin, **options)
    check.assertEqual([pt["space"]["used"] for pt in zero["resources"]["history"]], [0, 0, 500, None, 8000])
    partial = sample(project, admin, reading_id="mixta", start=zero["resources"]["at"],
                     source="Sonda S-82", cpu_percent=37, ram_mib=0, complete=False,
                     storage=dict(quota_mib=1000, used_mib=750, growth_mib_day=10),
                     charges=initial["resources"]["charges"][:1])["resources"]
    check.assertEqual((partial["space"]["percent"], partial["space"]["available"]), (75, 250))
    check.assertEqual(partial["space"]["full_on"], partial["at"] + timedelta(days=25))
    check.assertTrue(partial["space"]["soon"])
    check.assertFalse(partial["space"]["high"])
    check.assertTrue(partial["partial"])
    check.assertEqual(partial["missing"], ["confirmed", "charges"])
    for lang in ("es", "en"):
        page = browser.get(url, {"desde": zero["cut"], "consumo": "mes"}, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        cards, used, cost = figures(page)
        check.assertEqual((used, cost), ("750 MiB", "9,50 €" if lang == "es" else "9.50 €"))
        check.assertIn("Gasto parcial" if lang == "es" else "Partial spending", cards)
        check.assertFalse(any(elements(cards, id="cost-mismatch")))
        check.assertEqual(instants(one(cards, "cost-periods")), [partial["start"], partial["at"]] * 2)
        check.assertEqual([t.children[0] for t in elements(one(cards, "server-usage"), "dd")], ["37 %", "0 MiB"])
        history = one(cards, "resource-history")
        points = list(elements(history, "li"))
        check.assertEqual(len(points), 6)
        for point, row in zip(points, partial["history"], strict=True):
            check.assertIn(row["source"].split()[-1], point)
            check.assertEqual(instants(point), [row["start"], row["at"]])
        check.assertIn("0 %", points[1])
        check.assertIn("Pendiente de medición" if lang == "es" else "Not yet measured", points[1])
        check.assertIn("Cuota desconocida" if lang == "es" else "Unknown quota", points[2])
        check.assertIn("0 MiB", points[2])
        if lang == "es":
            check_average(page, confirmed=False, complete=False)
        else:
            check.assertIn("Some expenses have yet to be recorded", one(cards, "cost-average"))
            check.assertIn("No confirmations from this period", one(cards, "cost-average"))
        previous = links(history)[1]
        check.assertEqual(parse_qs(urlsplit(previous).query), {"desde": ["0"], "hasta": [str(zero["cut"])],
                                                               "consumo": ["mes"]})
        older = browser.get(url + previous, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        check.assertNotIn("Sonda S-82", older)
        check.assertIn("Sin crecimiento" if lang == "es" else "No growth", older)
        check.assertTrue(any(elements(figures(older)[0], "progress", value="0", max="1000")))

    latest = sample(project, admin, reading_id="nueva", source="Sonda S-83", ram_mib=320,
                    storage=dict(quota_mib=1000, used_mib=None))
    cards, used, _ = figures(browser.get(url).content.decode())
    check.assertIn("1.000 MiB", one(cards, "espacio"))
    check.assertEqual(used, "Ocupación pendiente de medición")
    check.assertFalse(any(elements(cards, "progress")))
    check.assertEqual([t.children[0] for t in elements(one(cards, "server-usage"), "dd")],
                      ["Pendiente de medición", "320 MiB"])
    history = one(cards, "resource-history")
    check.assertEqual(len(list(elements(history, "li"))), 6)
    check.assertIn("Ver lecturas anteriores", history)
    old = browser.get(url + links(history)[-1]).content.decode()
    check.assertEqual(figures(old)[1], "8.000 MiB")
    check.assertNotIn("Sonda S-", old)

    # Un reintento tardío conserva el actor y el contenido originales.
    second = get_user_model().objects.create_superuser(username="otra-gestora")
    check.assertEqual(sample(project, admin, **options), zero)
    check.assertEqual(sample(project, admin, cpu_percent=None, ram_mib=None), initial)
    for changes in (dict(cpu_percent=None), dict(ram_mib=0), dict(start=project.activated_at),
                    dict(storage=dict(options["storage"], used_mib=1))):
        with check.assertRaises(ValueError):
            sample(project, admin, **(options | changes))
    with check.assertRaises(ValueError):
        sample(project, second, **options)
    check.assertEqual(overview(project.pk, user=admin), latest)
    check.assertEqual(overview(project.pk, user=admin, until=zero["cut"]), zero)
    check.assertNotIn("Sonda S-", browser.get(f"/gestion/p/{other.pk}/").content.decode())
    for suffix in ("", "?vista=red", "biblioteca/"):
        check.assertNotIn("Sonda S-", client().get(f"/p/{project.pk}/" + suffix).content.decode())

    with transaction.atomic():
        check_reading_history(project, admin, browser, records, url)
        transaction.set_rollback(True)


def check_reading_history(project, admin, browser, records, url):
    """M30 · Dos sondas con intervalos solapados y un céntimo por lectura."""
    from types import SimpleNamespace
    from servidor.administracion.observatorio import HISTORY_SIZE, _resources, overview

    charge = dict(ref="sala-centimo", category="hosting", cents=1, basis="Uso de sala ficticia")
    full = sample(project, admin, reading_id="previa", charges=[charge], source="Sonda S-84",
                  cpu_percent=41, ram_mib=128, storage=dict(quota_mib=2000, used_mib=900))["resources"]
    latest = sample(project, admin, reading_id="huecos", charges=[charge], complete=False,
                    source="Sonda S-85", ram_mib=0, storage=dict(quota_mib=None, used_mib=40))["resources"]
    check.assertLess(latest["start"], full["at"])
    check.assertEqual(full["space"]["percent"], 45)
    check.assertEqual((latest["source"], latest["cpu_percent"], latest["ram_mib"]), ("Sonda S-85", None, 0))
    check.assertEqual(latest["space"]["used"], 40)
    for field in ("quota", "percent", "bar", "available", "full_on"):
        check.assertIsNone(latest["space"][field])
    history = latest["history"]
    check.assertEqual(len(history), HISTORY_SIZE)
    check.assertEqual(history[1], full["history"][0])
    check.assertEqual([row["cpu_percent"] for row in history], [None, 41, None, 37, 0, None])
    check.assertEqual([row["ram_mib"] for row in history], [0, 128, 320, 0, None, None])
    prior = overview(project.pk, user=admin, until=latest["older"])["resources"]
    check.assertEqual(prior["sequence"], latest["older"])
    check.assertIsNone(prior["older"])
    check.assertEqual([row["sequence"] for row in history + prior["history"]],
                      list(records.order_by("-sequence").values_list("sequence", flat=True)))
    check.assertEqual((latest["amount"], prior["amount"]), (Decimal("0.01"), Decimal("12")))

    # Solo las dos confirmaciones son sintéticas. Usar las lecturas almacenadas y su corte real.
    verdicts = {qid: SimpleNamespace(sequence=row.sequence, occurred_at=row.occurred_at)
                for qid, row in zip(("P30", "P31"), records.order_by("sequence")[:2], strict=True)}
    for reading, expected in ((full, Decimal("0.01")), (latest, None)):
        report = _resources(records.filter(sequence__lte=reading["sequence"]), verdicts)
        check.assertEqual(report["confirmed"], ["P30", "P31"])
        check.assertEqual(report["amount"], Decimal("0.01"))
        check.assertEqual([line["euros"] for line in report["lines"]], [Decimal("0.01")])
        check.assertEqual(report["average"], expected)
        check.assertEqual(report["partial"], expected is None)
        check.assertEqual(report["missing"], ["charges"] if expected is None else [])

    for lang, missing, unknown in (("es", "Pendiente de medición", "Cuota desconocida"),
                                   ("en", "Not yet measured", "Unknown quota")):
        cards, used, _ = figures(browser.get(url, HTTP_ACCEPT_LANGUAGE=lang).content.decode())
        check.assertEqual(used, "40 MiB")
        check.assertIn(unknown, one(cards, "unknown-quota"))
        check.assertFalse(any(elements(cards, "progress")))
        check.assertEqual([t.children[0] for t in elements(one(cards, "server-usage"), "dd")], [missing, "0 MiB"])
        points = list(elements(one(cards, "resource-history"), "li"))
        for point, row in zip(points, history, strict=True):
            check.assertIn(row["source"].split()[-1], point)
            check.assertEqual(instants(point), [row["start"], row["at"]])
            cpu = row["cpu_percent"]
            check.assertIn(missing if cpu is None else f"{cpu} %", point)


def check_capacity_projection(now):
    """M30 · Sobrecupo, crecimiento nulo, límite del calendario y alertas de la cuota compartida."""
    from servidor.administracion.observatorio import capacity

    # Sobrecupo: la barra queda acotada a la cuota y el porcentaje es real (>100).
    over = capacity(at=now, quota_mib=1000, used_mib=2500, growth_mib_day=10)
    check.assertEqual(over["available"], 0)
    check.assertEqual(over["bar"], 1000)
    check.assertEqual(over["percent"], 250)
    check.assertTrue(over["high"])
    check.assertTrue(over["soon"])
    check.assertEqual(over["full_on"], now)
    # El crecimiento nulo no suprime el aviso de un espacio ya lleno.
    over_flat = capacity(at=now, quota_mib=1000, used_mib=1200, growth_mib_day=0)
    check.assertEqual(over_flat["full_on"], now)
    check.assertTrue(over_flat["soon"])
    check.assertEqual(over_flat["bar"], 1000)
    check.assertEqual(over_flat["percent"], 120)

    # Crecimiento nulo con margen: sin fecha de llenado ni aviso de prontitud.
    flat = capacity(at=now, quota_mib=1000, used_mib=400, growth_mib_day=0)
    check.assertEqual(flat["available"], 600)
    check.assertEqual(flat["bar"], 400)
    check.assertEqual(flat["percent"], 40)
    check.assertIsNone(flat["full_on"])
    check.assertFalse(flat["soon"])
    check.assertFalse(flat["high"])

    # La proyección cae fuera del calendario representable: no se inventa una fecha.
    beyond = capacity(at=now, quota_mib=2**53 - 1, used_mib=0, growth_mib_day=1)
    check.assertEqual(beyond["available"], 2**53 - 1)
    check.assertEqual(beyond["bar"], 0)
    check.assertEqual(beyond["percent"], 0)
    check.assertIsNone(beyond["full_on"])
    check.assertFalse(beyond["soon"])
    check.assertFalse(beyond["high"])

    # A 10 MiB diarios, un MiB adelanta o retrasa el llenado 2 horas y 24 minutos.
    boundary = now + timedelta(days=30)
    step = timedelta(hours=2, minutes=24)
    for used, available, percent, high, soon, full_on in (
        (1199, 301, 79, False, False, boundary + step),
        (1200, 300, 80, True, False, boundary),
        (1201, 299, 80, True, True, boundary - step),
    ):
        for own in (0, 1100):
            reading = capacity(at=now, quota_mib=1500, used_mib=used, growth_mib_day=10, own_mib=own)
            check.assertEqual((reading["used"], reading["own"]), (used, own))
            check.assertEqual((reading["available"], reading["bar"], reading["percent"]),
                              (available, used, percent))
            check.assertIs(reading["high"], high)
            check.assertIs(reading["soon"], soon)
            check.assertEqual(reading["full_on"], full_on)


def check_reformulated_dependency(project, admin):
    """Dos cortes con P23 reformulada y H04 resuelta, sin confirmaciones ni actividad nueva."""
    from servidor.administracion.observatorio import overview
    from servidor.investigacion import ayuda, estructura, rondas
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    key = project.pk
    url = f"/gestion/p/{key}/"
    browser = client()
    browser.force_login(admin)
    before = sample(project, admin, reading_id="reforma-sin-confirmaciones")
    start = before["cut"]
    check.assertEqual(before["confirmed"], 0)
    check.assertIsNone(before["resources"]["average"])
    check.assertEqual(before["resources"]["missing"], ["confirmed"])
    rows = timeline(key)
    event = snapshot(key).nodes["P23"]["event_id"]
    new = record_version(project_id=key, question_id="P23", event_id=uuid4().hex, version=2,
                         text="¿Qué coste anual tiene el servicio?", author_id="Sol", origin="Ensayo",
                         reason="Reformulación de ensayo", rule_id=project.root.rule_id,
                         rule_version=project.root.rule_version)
    changed = reopen(key, user=admin, previous_event=event, event_id=new.pk, reason="Reformulación de ensayo")
    pending = overview(key, user=admin, until=changed.sequence)["operational"]
    check.assertNotIn("P23", [leaf["question"] for leaf in pending["leaves"]])
    node = snapshot(key).nodes["P23"]
    # La reformulación aún no puede recibir trabajo hasta que se valide H04.
    with check.assertRaises(PermissionDenied):
        rondas.simulate_proposals(key, new.pk, version=2)
    review = approve_quote(project)
    check.assertGreater(review.sequence, changed.sequence)
    selected, _ = rondas.simulate_proposals(key, new.pk, version=2)
    rondas.simulate_reveal(key, new.pk, version=2)
    decision = estructura.decide(key, new.pk, actor_id="Equipo de ensayo", selected=selected, scope=node["scope"],
                                 closure_criteria=node["closure_criteria"], dissent=[], reason="Importe anual acotado",
                                 assessment=dict(bounded=True, independent_check=True, little_gain=True))
    end = decision.sequence
    view = overview(key, user=admin, since=start, until=end)
    check.assertEqual(view["comparison"], dict(since=start, atomic=4, confirmed=0, net=0,
                                               added=[], removed=[], closed=[], reopened=[]))
    check.assertEqual(view["evolution"], [(start, 4, 0), (changed.sequence, 3, 0),
                                           (end, 4, 0)])
    check.assertEqual(view["nodes"]["P23"]["text"], "¿Qué coste anual tiene el servicio?")
    check.assertEqual(view["progress"], {})
    inputs = {item["question"]: item["states"] for item in view["inputs"]}
    check.assertEqual(set(inputs), {"P23", "P31"})
    annual_before, annual_after = inputs["P23"]
    check.assertEqual((annual_before["ready"], annual_after["ready"]), (False, True))
    check.assertEqual(annual_after["missing"], [])
    alt_before, alt_after = inputs["P31"]
    check.assertEqual((annual_before["version"], annual_after["version"]), (1, 2))
    check.assertIn("P17", alt_before["missing"])
    check.assertEqual(alt_after["missing"], ["P30"])
    check.assertFalse(alt_after["ready"])
    leaves = {leaf["question"]: leaf for leaf in view["operational"]["leaves"]}
    check.assertEqual(set(leaves), {"P17", "P23", "P30", "P31"})
    check.assertEqual(leaves["P23"]["version"], 2)
    check.assertEqual(leaves["P31"]["awaiting"], [])
    check.assertEqual(leaves["P23"]["state"], "sin_convocatoria")
    check.assertEqual(view["operational"]["confirmed"], [])
    check.assertEqual(view["requests"], [])
    check.assertEqual(view["blocked"], [dict(question="P31", missing=["P30"])])
    # Las versiones ajenas a la reforma conservan sus hitos anteriores.
    for q in ("P1", "P17", "P30", "P31"):
        check.assertEqual(view["operational"]["times"]["versions"][q],
                          before["operational"]["times"]["versions"][q])
    check.assertEqual(view["operational"]["times"]["versions"]["P23"]["version"], 2)

    def verify_period(last):
        check.assertEqual(overview(key, user=admin, since=start, until=end), view)
        check.assertEqual(overview(key, user=admin, until=start), before)
        for locale in ("es", "en"):
            check.assertEqual(rows.last().sequence, last)
            page = browser.get(url, {"desde": start, "hasta": end}, HTTP_ACCEPT_LANGUAGE=locale)
            _, section = valid_board(page, locale)
            check.assertNotIn("H998", str(section))
            counts(section, (5, 0, 1, 0))
            metric(section, "added", 0)
            metric(section, "reopened", 0)
            check_period(section, view, locale)
            check.assertEqual(rows.last().sequence, last)

    verify_period(end)
    # Un evento posterior no altera el periodo ya consultado ni su lectura de espacio.
    future = ayuda.request_help(key, snapshot(key).nodes["P17"]["event_id"], request_id="H998",
                                actor_id="Vega", category="datos", attempts="Anexo",
                                need="Consulta posterior al corte", responsible="Equipo", action="Consultar")
    check.assertGreater(future.sequence, end)
    verify_period(future.sequence)


def exercise():
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import AnonymousUser
    from servidor.investigacion.grafo import merge
    from pruebas.correccion_case import exercise as correction
    from pruebas.salas import examples
    from servidor.administracion.observatorio import capacity, overview
    from servidor.investigacion.acciones import append, timeline

    browser, admin = administrator()
    full, waiting = examples(admin=admin)
    key = waiting.pk
    url = f"/gestion/p/{key}/"
    web = client()
    check.assertEqual(web.get(url).status_code, 403)
    empty = browser.get(url).content.decode()
    check.assertIn("Sin lectura de capacidad", empty)
    check_average(empty, confirmed=False, complete=False)
    for func, args in ((overview, (key,)), (sample, (waiting,))):
        with check.assertRaises(PermissionDenied):
            if func == overview:
                func(*args, user=AnonymousUser())
            else:
                func(*args, AnonymousUser())
    with transaction.atomic():
        manager = client()
        manager.force_login(admin)
        check_campus(waiting, manager, admin)
        transaction.set_rollback(True)
    check_operational(waiting, admin)
    check_version_times(waiting, admin, browser)
    with transaction.atomic():
        check_reformulated_dependency(waiting, admin)
        transaction.set_rollback(True)
    # Fallo tras insertar el evento, antes de confirmar la transacción.
    def interrupted(*args, **kwargs):
        append(*args, **kwargs)
        raise RuntimeError("Lectura interrumpida")

    previous = timeline(key).last().sequence
    with patch("servidor.administracion.observatorio.append", interrupted):
        with check.assertRaisesRegex(RuntimeError, "Lectura interrumpida"):
            sample(waiting, admin)
    check.assertIsNone(overview(key, user=admin)["resources"])
    initial = sample(waiting, admin)
    check.assertEqual(initial["cut"], previous + 1)
    _, section = board(browser.get(url).content.decode())
    counts(section, (5, 0, 2, 1))
    check.assertIn(f"#0 → #{initial['cut']}", section)
    check.assertEqual(sample(waiting, admin), initial)
    # La respuesta se perdió y la segunda consulta enumera los cargos al revés.
    rent, share = initial["resources"]["charges"]
    check.assertEqual(sample(waiting, admin, charges=[share, rent, share.copy()]), initial)
    for changed in (dict(rent, cents=951), dict(rent, basis="Otra atribución")):
        with check.assertRaises(ValueError):
            sample(waiting, admin, charges=[share, changed])
    check.assertEqual(overview(key, user=admin), initial)
    # P17 alimenta a P23 y P31. Los enlaces no añaden hojas ni cierres.
    before_links = timeline(key).filter(kind="tree.requires").first().sequence - 1
    shared = overview(key, user=admin, since=before_links)
    check.assertEqual(shared["atomic"], 4)
    check.assertEqual(shared["comparison"], dict(since=before_links, atomic=4, confirmed=0,
                      net=0, added=[], removed=[], closed=[], reopened=[]))
    first_leaf = timeline(key).filter(kind="tree.decision", data__decision="atomic").first().sequence
    growth = overview(key, user=admin, since=first_leaf - 1, until=initial["cut"])["comparison"]
    check.assertEqual(growth["added"], ["P17", "P23", "P30", "P31"])
    check.assertEqual(growth["net"], 4)
    check.assertEqual(growth["closed"], [])
    page = browser.get(url, {"desde": first_leaf - 1, "hasta": initial["cut"]}).content.decode()
    _, section = board(page)
    metric(section, "added", "+4", ["P17", "P23", "P30", "P31"])
    metric(section, "reopened", 0)
    chart, = elements(section, "svg", **{"class": "obs-chart"})
    check.assertIn("de 0 a 4", chart)
    delta, = elements(section, "p", **{"class": "obs-delta"})
    check.assertIn("+4", delta)
    for end in (1, 0):
        params = dict(desde=2, hasta=end, consumo="semana")
        response = browser.get(url, params)
        check.assertEqual(response.status_code, 200)
        check_milestone_error(response.content.decode(), params, "es")
    for query in ("desde=-1", "desde=999999&hasta=1", "hasta=999999", "desde=1&desde=2", "hasta=abc",
                  "desde=2&hasta=1&hasta=0", "desde=2&hasta=1&consumo=otro", "desde=2&hasta=1&fecha_desde=2026-01-01"):
        check.assertEqual(browser.get(url + "?" + query).status_code, 404)
    member = get_user_model().objects.create_user(username="visitante")
    visitor = client()
    visitor.force_login(member)
    check.assertEqual(visitor.get(url, {"desde": 1}).status_code, 403)
    with check.assertRaises(PermissionDenied):
        overview(key, user=member, since=1)
    with check.assertRaises(PermissionDenied):
        sample(waiting, member, reading_id="sin-permiso")
    check.assertEqual(initial["requests"], ["H04"])
    check.assertEqual({b["question"] for b in initial["blocked"]}, {"P23", "P31"})
    check.assertEqual(initial["confirmed"], 0)
    check.assertEqual(initial["resources"]["amount"], 12)
    check.assertIsNone(initial["resources"]["average"])
    check.assertEqual(initial["resources"]["space"]["full_on"], initial["resources"]["at"] + timedelta(days=20))
    check.assertEqual(len(initial["resources"]["charges"]), 2)
    check.assertEqual([line["euros"] for line in initial["resources"]["lines"]],
                      [Decimal("9.50"), Decimal("2.50")])
    check.assertEqual(initial["resources"]["missing"], ["confirmed"])
    check.assertFalse(initial["resources"]["partial"])
    check.assertIsNone(overview(key, user=admin, until=initial["cut"] - 1)["resources"])
    check.assertEqual(overview(full.pk, user=admin)["requests"], [])
    check.assertIsNone(overview(full.pk, user=admin)["resources"])
    check.assertEqual(sample(full, admin)["confirmed"], 0)
    check.assertEqual(timeline(key).filter(kind="admin.resources").count(), 1)
    for changes in (dict(complete=False), dict(source="Nueva sonda")):
        with check.assertRaises(ValueError):
            sample(waiting, admin, **changes)
    invalid = dict(ref="x", category="hosting", cents=1, basis="Uso local")
    for charges in ([dict(invalid, category="founder")], [invalid, dict(invalid, cents=2)],
                    [dict(invalid, cents=True)], [dict(invalid, cents=-1)]):
        with check.assertRaises(ValueError):
            sample(waiting, admin, reading_id="otro", charges=charges)
    check.assertEqual(timeline(key).last().sequence, initial["cut"])
    with transaction.atomic():
        with check.assertRaises(PermissionDenied):
            sample(waiting, AnonymousUser(), reading_id="otro")
        retry = sample(waiting, admin, reading_id="otro")
        check.assertEqual(retry["cut"], initial["cut"] + 1)
        check.assertEqual(sample(waiting, admin, reading_id="otro"), retry)
        transaction.set_rollback(True)
    for lang in ("es", "en"):
        page = browser.get(url, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        for token in ("F-17", "sala-02", "H04", "P23", "P31", "80 %",
                      "Promedio pendiente" if lang == "es" else "Average pending",
                      "menos de 30 días" if lang == "es" else "Less than 30 days"):
            check.assertIn(token, page)
        cards, used, amount = figures(page)
        check.assertEqual((used, amount), ("8.000 MiB", "12,00 €") if lang == "es" else ("8,000 MiB", "12.00 €"))
        items = one(cards, "cost-lines")
        check.assertEqual([node.children[0] for node in elements(items, "dd")],
                          ["9,50 €", "2,50 €"] if lang == "es" else ["9.50 €", "2.50 €"])
        check.assertNotIn("950", items)
        check.assertNotIn("250", items)
        for label in (("Alojamiento", "Recursos compartidos") if lang == "es" else ("Hosting", "Shared resources")):
            check.assertIn(label, items)
        expected = [waiting.activated_at, initial["resources"]["at"]]
        check.assertEqual(instants(one(cards, "cost-periods")), expected * 2)
        check.assertFalse(any(elements(cards, id="cost-mismatch")))
        check.assertFalse(any(elements(cards, id="resource-history")))
        check.assertEqual([dd.children[0] for dd in elements(one(cards, "server-usage"), "dd")],
                          ["Pendiente de medición" if lang == "es" else "Not yet measured"] * 2)
        if lang == "es":
            check_average(page, confirmed=False)
        else:
            check.assertNotIn("Inventario ficticio", cards)
            check.assertNotIn("Una cuarta parte", cards)
            check.assertIn("No confirmations from this period", cards)
        for suffix in ("", "?vista=red", "biblioteca/"):
            public = web.get(f"/p/{key}/" + suffix, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
            for secret in ("F-17", "sala-02", "admin.resources", "consumo-01"):
                check.assertNotIn(secret, public)
    check.assertEqual(web.get(f"/p/{key}/?corte={initial['cut']}").status_code, 404)
    now = datetime.now(UTC)

    def disk(used, growth=None):
        return capacity(at=now, quota_mib=1000, used_mib=used, growth_mib_day=growth)

    check.assertFalse(disk(799)["high"])
    check.assertTrue(disk(800)["high"])
    check.assertFalse(disk(700, 10)["soon"])
    check.assertTrue(disk(701, 10)["soon"])
    check.assertEqual(disk(1001)["available"], 0)
    check.assertIsNone(disk(None, 7)["full_on"])
    check.assertIsNone(disk(10, 0)["full_on"])
    check.assertIsNone(disk(10)["full_on"])
    check.assertFalse(disk(10)["soon"])
    check.assertEqual(disk(700, 10)["full_on"], now + timedelta(days=30))
    for values in ((0, 0), (100, True), (None, -1)):
        with check.assertRaises(ValueError):
            capacity(at=now, quota_mib=values[0], used_mib=values[1])
    check_capacity_projection(now)
    current = sample(waiting, admin, reading_id="sin-lectura", charges=None, complete=False,
                     storage=dict(quota_mib=None, used_mib=None))
    check.assertIsNone(current["resources"]["amount"])
    check.assertIsNone(current["resources"]["lines"])
    check.assertEqual(current["resources"]["missing"], ["confirmed", "charges"])
    check.assertEqual(overview(key, user=admin, until=initial["cut"]), initial)
    missing = browser.get(url).content.decode()
    check.assertIn("Gasto pendiente", missing)
    check.assertIn("Ocupación pendiente de medición", missing)
    check.assertIn("Cuota desconocida", one(parse_html(missing), "unknown-quota"))
    check_average(missing, confirmed=False, complete=False)
    check.assertNotIn("<progress", missing)
    check.assertFalse(current["resources"]["space"]["high"])
    check.assertFalse(current["resources"]["space"]["soon"])

    for used in (500, 0):
        sample(waiting, admin, reading_id=f"sin-cuota-{used}",
               storage=dict(quota_mib=None, used_mib=used, growth_mib_day=10))
        for lang, label in (("es", "Espacio usado"), ("en", "Used space")):
            partial = browser.get(url, HTTP_ACCEPT_LANGUAGE=lang).content.decode()
            cards, displayed, amount = figures(partial)
            check.assertIn(label, one(cards, "espacio"))
            check.assertEqual(displayed, f"{used} MiB")
            check.assertIn("Cuota desconocida" if lang == "es" else "Unknown quota", one(cards, "unknown-quota"))
            check.assertNotIn("Disponibles" if lang == "es" else "Available", one(cards, "espacio"))
            check.assertIn("Previsión de llenado pendiente" if lang == "es" else "Storage forecast pending", partial)
            check.assertNotIn("<progress", partial)
            check.assertNotIn("Ocupación pendiente de medición", partial)

    check_measurements(waiting, full, admin, browser, initial)

    for later in (False, True):
        readings = []
        project, _, _ = correction(admin=admin, later=later, on_confirmed=lambda p: readings.append(
            sample(p, admin, reading_id="antes-de-revisar")))
        prior = readings[0]
        check.assertEqual(prior["resources"]["average"], Decimal("12.00"))
        live = overview(project.pk, user=admin)
        check.assertEqual(live["resources"]["confirmed"], ["P30"] if later else [])
        check.assertEqual(prior["operational"]["counts"]["confirmada"], 1)
        check.assertEqual(live["operational"]["counts"]["confirmada"], int(later))
        check.assertEqual(prior["operational"]["confirmed"], ["P30"])
        check.assertEqual(live["operational"]["confirmed"], ["P30"] if later else [])
        check.assertNotIn("P30", prior["operational"]["provisional"])
        check.assertEqual(live["resources"]["amount"], 12)
        check.assertEqual(live["resources"]["average"], Decimal("12.00") if later else None)
        check.assertEqual(overview(project.pk, user=admin, until=prior["cut"]), prior)
        start = prior["cut"]
        end = live["cut"]
        verdict = timeline(project.pk).filter(kind="closure.verdict").last().sequence
        before = overview(project.pk, user=admin, until=verdict - 1)["operational"]
        debate = next(leaf for leaf in before["leaves"] if leaf["question"] == "P30")
        # El ensayo de dictamen registra la síntesis y una segunda versión que responde a la objeción.
        check.assertEqual((debate["state"], debate["proposals"], debate["decided"]), ("deliberacion", 2, False))
        check.assertIn("P30", before["provisional"])
        check.assertEqual(before["times"], prior["operational"]["times"])
        revised = next(leaf for leaf in live["operational"]["leaves"] if leaf["question"] == "P30")
        check.assertEqual(revised["decided"], later)
        closed = overview(project.pk, user=admin, since=verdict - 1, until=start)["comparison"]
        check.assertEqual(closed["closed"], ["P30"])
        check.assertEqual(closed["net"], 0)
        comparison = overview(project.pk, user=admin, since=start, until=end)["comparison"]
        check.assertEqual(comparison["reopened"], [] if later else ["P30"])
        check.assertEqual(comparison["closed"], [])
        check.assertEqual(comparison["net"], 0)
        panel = f"/gestion/p/{project.pk}/"
        if not later:
            for lang in ("es", "en"):
                page = browser.get(panel, {"desde": start, "hasta": end},
                                   HTTP_ACCEPT_LANGUAGE=lang).content.decode()
                metric(board(page)[1], "reopened", 1, ["P30"])
                check.assertIn("Reaperturas" if lang == "es" else "Reopenings", page)
                check.assertIn("Promedio pendiente" if lang == "es" else "Average pending", page)
                cards, _, amount = figures(page)
                check.assertEqual(amount, "12,00 €" if lang == "es" else "12.00 €")
                check.assertIn("Los periodos no coinciden." if lang == "es" else "The periods do not match.",
                               one(cards, "cost-mismatch"))
                periods = one(cards, "cost-periods")
                check.assertIn(f"#{start} → #{end}", periods)
                check.assertIn(f"#{start}", list(elements(periods, "dt"))[1])
                check.assertEqual(instants(periods), [prior["resources"]["at"],
                                  timeline(project.pk).get(sequence=end).occurred_at,
                                  project.activated_at, prior["resources"]["at"]])
                if lang == "es":
                    check_average(page, confirmed=False)
            historical = browser.get(panel, {"desde": verdict - 1, "hasta": start}).content.decode()
            metric(board(historical)[1], "closed", 1, ["P30"])
            check_average(historical, amount="12,00 €")
            # Basta con que difiera un extremo. El gasto no se vuelve a atribuir.
            for query in ({"desde": start, "hasta": start}, {"desde": 0, "hasta": end}):
                cards, _, amount = figures(browser.get(panel, query).content.decode())
                check.assertIn("Los periodos no coinciden.", one(cards, "cost-mismatch"))
                check.assertEqual(amount, "12,00 €")
                check.assertIn(f"Gasto registrado · #{start}", cards)
        info = sample(project, admin)
        resources = info["resources"]
        check.assertEqual(resources["confirmed"], ["P30"] if later else [])
        check.assertEqual(resources["amount"], 12)
        check.assertEqual(resources["average"], Decimal("12.00") if later else None)
        if later:
            after = sample(project, admin, reading_id="posterior", start=resources["at"])
            check.assertEqual(after["resources"]["confirmed"], [])
            check.assertEqual(after["confirmed"], 1)
            check.assertEqual(after["resources"]["amount"], 12)
            check.assertIsNone(after["resources"]["average"])
            page = browser.get(panel, {"desde": info["cut"], "hasta": after["cut"]}).content.decode()
            check.assertIn("Primeras confirmaciones del periodo vigentes al corte · 0", page)
            cards, _, amount = figures(page)
            check.assertEqual(amount, "12,00 €")
            check.assertFalse(any(elements(cards, id="cost-mismatch")))
            check_average(page, confirmed=False)
            partial = sample(project, admin, reading_id="parcial", complete=False)
            check.assertIsNone(partial["resources"]["average"])
            check.assertTrue(partial["resources"]["partial"])
            check.assertEqual(partial["resources"]["missing"], ["charges"])
            page = browser.get(panel).content.decode()
            cards, _, amount = figures(page)
            check.assertEqual(amount, "12,00 €")
            check.assertIn("Gasto parcial", cards)
            check_average(page, complete=False)
            sample(project, admin, reading_id="sin-importe", charges=None, complete=False)
            page = browser.get(panel).content.decode()
            check.assertIn("Primeras confirmaciones del periodo vigentes al corte · 1 · P30", page)
            check.assertIn("Gasto pendiente de medición", page)
            check.assertNotIn("Gasto parcial", one(parse_html(page), "gastos"))
            check_average(page, complete=False)
            free = sample(project, admin, reading_id="sin-cargos", charges=[])
            check.assertEqual(free["resources"]["amount"], 0)
            check.assertEqual(free["resources"]["average"], 0)
            page = browser.get(panel).content.decode()
            check.assertEqual(figures(page)[2], "0,00 €")
            check_average(page, amount="0,00 €")
            check.assertEqual(free["resources"]["missing"], [])
            history = overview(project.pk, user=admin, until=info["cut"])
            check.assertEqual(history["resources"]["average"], Decimal("12.00"))
            merge(project.pk, duplicate="P30", target="P31", actor_id="equipo",
                  reason="Unificar preguntas en el ensayo de alcance")
            merged = overview(project.pk, user=admin, since=free["cut"])
            check.assertEqual(merged["comparison"]["net"], -1)
            check.assertEqual(merged["comparison"]["removed"], ["P30"])
            check.assertEqual(merged["comparison"]["reopened"], [])
            check.assertIsNone(merged["resources"]["average"])
            page = browser.get(panel, {"desde": free["cut"]}).content.decode()
            check.assertEqual(figures(page)[2], "0,00 €")
            check_average(page, confirmed=False)
            _, section = board(page)
            metric(section, "reopened", 0)
            removed, = elements(section, **{"data-scope": "removed"})
            check.assertIn("P30", removed)
            check.assertFalse(links(removed))
            historical = browser.get(panel, {"desde": verdict - 1, "hasta": start}).content.decode()
            check_average(historical, amount="12,00 €")
            _, section = board(historical)
            closed, = elements(section, **{"data-scope": "closed"})
            href, = links(closed)
            page = parse_html(web.get(href).content.decode())
            check.assertIn("P30 · v1", next(elements(page, id="ficha")))
            check.assertEqual(overview(project.pk, user=admin, until=start), prior)
        else:
            check.assertEqual(info["confirmed"], 0)
    check_window_alignment()
    check_chart()
    check_days(waiting, full, browser, admin)
    check_panel_rotation(waiting, full, admin)
    check_progress_moment(waiting, admin)
    print("80 % · 30 días · 12 EUR · 1 confirmación vigente · 0 tras reabrir")


if __name__ == "__main__":
    setup(Path(sys.argv[1]))
    exercise()
