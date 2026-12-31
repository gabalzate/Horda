"""T048. Periodos, gráficos, hitos y estado operativo del panel."""
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.test.html import parse_html

from pruebas.idioma_selector import elements, language_destination, notice_form
from pruebas.portal_case import check


def check_window_alignment():
    """La lectura debe coincidir en ambos extremos y en la secuencia de cierre."""
    from servidor.administracion.actividad import _activity_window

    opening = datetime(2030, 3, 1, 9, tzinfo=UTC)
    closing = datetime(2030, 3, 1, 18, tzinfo=UTC)
    first, last = dict(number=12, at=opening), dict(number=20, at=closing)
    report = dict(start=opening, at=closing, sequence=20)
    aligned = _activity_window({}, first, last, report)
    check.assertEqual(aligned, dict(start=opening, at=closing, mismatch=False))
    # El movimiento siguiente comparte el instante de cierre.
    shared = _activity_window({}, first, dict(number=21, at=closing), report)
    check.assertEqual(shared, dict(start=opening, at=closing, mismatch=True))
    check.assertTrue(_activity_window({}, first, last, dict(report, sequence=21))["mismatch"])
    day = dict(fecha_desde="2030-03-01", fecha_hasta="2030-03-01")
    wide = _activity_window(dict(day, fecha_hasta="2030-03-02"), first, last, report)
    check.assertEqual((wide["start"], wide["at"]),
                      (datetime(2030, 3, 1, tzinfo=UTC), datetime.combine(date(2030, 3, 2), time.max, UTC)))
    check.assertTrue(wide["mismatch"])
    check.assertTrue(_activity_window(day, first, last, report)["mismatch"])
    whole = dict(start=datetime.combine(opening.date(), time.min, UTC),
                 at=datetime.combine(closing.date(), time.max, UTC), sequence=20)
    exact = _activity_window(day, first, last, whole)
    check.assertEqual((exact["start"], exact["at"]), (whole["start"], whole["at"]))
    check.assertFalse(exact["mismatch"])
    check.assertTrue(_activity_window(day, first, dict(number=21, at=closing), whole)["mismatch"])
    check.assertFalse(_activity_window(day, first, last, None)["mismatch"])


def check_chart():
    """Un corte único y saltos desiguales conservan las coordenadas de cada serie."""
    from servidor.administracion.actividad import _chart

    flat = _chart([(7, 0, 0)])
    check.assertEqual(flat["atomic"], "M48 130.0H496")
    check.assertEqual(flat["confirmed"], "M48 130.0H496")
    check.assertEqual((flat["atomic_end"], flat["confirmed_end"]), ("130.0", "130.0"))
    check.assertEqual(flat["ticks"], [(0, "130.0"), (1, "14.0")])
    held = _chart([(9, 2, 1)])
    check.assertEqual(held["atomic"], "M48 14.0H496")
    check.assertEqual(held["confirmed"], "M48 72.0H496")
    check.assertEqual((held["atomic_end"], held["confirmed_end"]), ("14.0", "72.0"))
    check.assertEqual(held["ticks"], [(0, "130.0"), (1, "72.0"), (2, "14.0")])
    # Intervalos de 1, 7 y 28 movimientos sobre un alcance de 36.
    uneven = _chart([(4, 0, 0), (5, 1, 0), (12, 3, 1), (40, 4, 2)])
    check.assertEqual(uneven["atomic"], "M48 130.0H60.44V101.0H147.56V43.0H496.0V14.0H496")
    check.assertEqual(uneven["confirmed"], "M48 130.0H60.44V130.0H147.56V101.0H496.0V72.0H496")
    check.assertEqual((uneven["atomic_end"], uneven["confirmed_end"]), ("14.0", "72.0"))
    check.assertEqual(uneven["ticks"], [(0, "130.0"), (1, "101.0"), (2, "72.0"), (3, "43.0"), (4, "14.0")])
    # El máximo de cinco requiere redondear la escala hasta seis.
    tight = _chart([(2, 1, 1), (3, 5, 2)])
    check.assertEqual(tight["atomic"], "M48 110.67H496.0V33.33H496")
    check.assertEqual(tight["confirmed"], "M48 110.67H496.0V91.33H496")
    check.assertEqual(tight["ticks"], [(0, "130.0"), (2, "91.33"), (4, "52.67"), (6, "14.0")])
    for series in (uneven, tight):
        for name in ("atomic", "confirmed"):
            check.assertTrue(series[name].endswith("V" + series[name + "_end"] + "H496"))


def check_panel_rotation(project, other, user):
    """Trece periodos entre dos pestañas caducan la clave más antigua de la sesión."""
    from types import SimpleNamespace
    from servidor.administracion.actividad import panel_return, remember_panel

    session = {}
    tabs = [SimpleNamespace(session=session, GET={}, user=user) for _ in range(2)]
    projects = (project, other)
    keys = [remember_panel(tabs[i % 2], projects[i % 2], {"desde": i, "hasta": 40}) for i in range(13)]
    check.assertEqual(list(session["activity_periods"]), keys[1:])
    check.assertEqual(remember_panel(tabs[1], project, {"desde": 12, "hasta": 40}), keys[-1])
    check.assertEqual(len(session["activity_periods"]), 12)

    def context_for(request, key, target):
        request.GET = {"panel": key}
        context = {"position_query": {}}
        panel_return(request, target, context)
        return context

    empty = {"position_query": {}}
    check.assertEqual(context_for(tabs[0], keys[0], project), empty)
    recent = context_for(tabs[1], keys[-1], project)
    check.assertEqual(recent["position_query"], {"panel": keys[-1]})
    check.assertIn("panel_url", recent)
    check.assertEqual(context_for(tabs[1], keys[-1], other), empty)
    check.assertEqual(context_for(tabs[0], keys[1], project), empty)
    separate = SimpleNamespace(session={}, user=user)
    check.assertEqual(context_for(separate, keys[-1], project), empty)
    # Compartir la sesión y conocer su clave no acreditan la identidad del titular.
    missing = SimpleNamespace(is_superuser=True, is_active=True)
    unidentified = SimpleNamespace(session=session, user=missing)
    check.assertEqual(context_for(unidentified, keys[-1], project), empty)


def check_progress_moment(project, admin):
    """El avance histórico enlaza al último corte público disponible en su periodo."""
    from types import SimpleNamespace
    from django.db import connection
    from django.http import Http404, QueryDict
    from servidor.administracion.actividad import ReversedPeriod, board as board_view, feed, period
    from servidor.administracion.observatorio import overview
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.navegacion import public_cut

    key = project.pk
    nodes = snapshot(key).nodes
    last = timeline(key).last()
    noon = datetime(last.occurred_at.year + 1, 5, 1, 12, tzinfo=UTC)
    request = SimpleNamespace(user=admin, session={}, GET={})

    def recorded(at, code, note):
        try:
            with editing(key) as locked:
                stamp = at.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                connection.connection.create_function("strftime", -1, lambda fmt, when: stamp)
                return append(locked, nodes[code]["event_id"], kind="handoff.progress", actor_id="Vega",
                              reason=note, data=dict(note=note))
        finally:
            connection.close()

    def question_links(value):
        if isinstance(value, dict):
            for name, item in value.items():
                if name in ("href", "objection_href") and isinstance(item, str) and "pregunta=" in item:
                    yield item
                yield from question_links(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                yield from question_links(item)

    progress = recorded(noon, "P30", "Avance entre dos días")
    future = recorded(noon + timedelta(days=2), "P31", "Avance posterior")
    dates = list(public_cut(project, {})[1])

    def historical(start, end, expected_cut):
        params = QueryDict(urlencode(dict(fecha_desde=start.isoformat(), fecha_hasta=end.isoformat())))
        query, since, cut = period(project, params)
        check.assertEqual(cut, expected_cut)
        activity = overview(key, user=admin, since=since, until=cut)
        result = board_view(request, project, activity, query, [])
        moment = max((n for n in dates if n <= cut), default=None)
        check.assertEqual((result["moment"], result["live"]), (moment, False))
        hrefs = list(question_links(result))
        if moment is None:
            check.assertEqual(hrefs, [])
        else:
            check.assertTrue(hrefs)
            for href in hrefs:
                check.assertEqual(parse_qs(urlsplit(href).query)["corte"], [str(moment)])
        return result

    day = noon.date()
    result = historical(day - timedelta(days=1), day, progress.sequence)
    item, = result["progress"]
    check.assertEqual((item["code"], item["at"]), ("P30", progress.occurred_at))
    check.assertEqual(urlsplit(item["href"]).fragment, "ficha")
    later = day + timedelta(days=2)
    following = historical(later, later, future.sequence)
    # Último avance de cada rama al corte, aunque se iniciara antes del intervalo.
    check.assertEqual({row["code"]: row["at"] for row in following["progress"]},
                      {"P30": progress.occurred_at, "P31": future.occurred_at})
    eve = timeline(key).first().occurred_at.date() - timedelta(days=1)
    earliest = date.min.isoformat()
    previous = eve.isoformat()
    inverted = dict(fecha_desde=previous, fecha_hasta=earliest, consumo="semana")
    with check.assertRaises(ReversedPeriod) as err:
        period(project, QueryDict(urlencode(inverted)))
    check.assertEqual((err.exception.query, err.exception.since, err.exception.until), (inverted, 0, 0))
    ordered = dict(inverted, fecha_desde=earliest, fecha_hasta=previous)
    check.assertEqual(period(project, QueryDict(urlencode(ordered))), (ordered, 0, 0))
    quiet = historical(eve, eve, 0)
    check.assertIsNone(quiet["moment"])
    check.assertEqual(quiet["progress"], [])
    live = board_view(request, project, overview(key, user=admin, since=0), {}, [])
    check.assertTrue(live["live"])
    check.assertEqual(live["feed"], feed(project, future.sequence))
    check.assertEqual({row["code"] for row in live["progress"]}, {"P30", "P31"})
    for row in live["progress"]:
        check.assertNotIn("corte", parse_qs(urlsplit(row["href"]).query))
    request.GET = QueryDict("pregunta=P30")
    scoped = board_view(request, project, overview(key, user=admin, since=0), {}, [])
    check.assertEqual(scoped["feed"], feed(key, future.sequence, "P30"))
    check.assertEqual(scoped["feed"][-1]["orden"], progress.sequence)
    step = next(s for s in scoped["tracking"]["steps"] if s["question_id"] == "P30")
    check.assertEqual(scoped["next_action"], step["next"])
    for invalid in ("pregunta=P30&pregunta=P31", "pregunta=inexistente"):
        request.GET = QueryDict(invalid)
        with check.assertRaises(Http404):
            board_view(request, project, overview(key, user=admin, since=0), {}, [])


def check_operational(project, admin):
    """T012, T014, T027 y T048. Actividad y convocatoria de la versión vigente."""
    from servidor.administracion.observatorio import overview
    from servidor.agentes import mercado
    from servidor.investigacion import estructura, rondas
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import reopen, snapshot
    from servidor.investigacion.history import record_version

    key = project.pk
    base = overview(key, user=admin)
    reading = base["operational"]
    check.assertEqual(reading["cut"], base["cut"])
    check.assertFalse(reading["paused"])
    leaves = {leaf["question"]: leaf for leaf in reading["leaves"]}
    check.assertEqual(set(leaves), {"P17", "P23", "P30", "P31"})
    check.assertEqual(sum(reading["counts"].values()), len(leaves))
    check.assertEqual(leaves["P23"]["pending"], ["P17"])
    check.assertIn("P17", leaves["P23"]["missing"])
    check.assertIsNone(leaves["P23"]["authorization"])
    check.assertEqual(leaves["P17"]["state"], "insumos_pendientes")
    check.assertEqual(reading["counts"]["insumos_pendientes"], 3)
    check.assertEqual(reading["counts"]["espera_autorizacion"], 0)
    # Las cuatro hojas acaban de declararse atómicas, antes de añadir requisitos.
    initial = timeline(key).filter(kind="tree.requires").first().sequence - 1
    fresh = overview(key, user=admin, until=initial)["operational"]
    check.assertEqual(fresh["counts"]["sin_convocatoria"], 4)
    for leaf in fresh["leaves"]:
        check.assertIsNone(leaf["progress"])
        check.assertIsNone(leaf["call"])
        check.assertIsNone(leaf["authorization"])
        check.assertEqual((leaf["advances"], leaf["proposals"]), (0, 0))
        check.assertFalse(leaf["decided"])

    def discount(view):
        return next(item for item in view["operational"]["leaves"] if item["question"] == "P30")

    with transaction.atomic():
        event = snapshot(key).nodes["P30"]["event_id"]
        with editing(key) as locked:
            first = append(locked, event, kind="handoff.progress", actor_id="Vega",
                           reason="Avance comprobable de ensayo", data=dict(note="Primer avance"))
            later = append(locked, event, kind="handoff.progress", actor_id="Vega",
                           reason="Segundo avance", data=dict(note="Segundo avance"))
        check.assertEqual(discount(overview(key, user=admin, until=first.sequence))["progress"], first.occurred_at)
        mercado.publish_task(key, event, task_id="descuento-operativo", role="check", target_version="V1",
                             skill="costes", estimated_minutes=10, estimated_tokens=400, priority=1,
                             actor_id="Vega", reason="Comprobar el descuento")
        call = timeline(key, event_id=event).get(kind="market.publish", data__task_id="descuento-operativo")
        view = overview(key, user=admin, since=initial)
        leaf = discount(view)
        check.assertEqual(leaf["state"], "sin_propuestas")
        check.assertEqual(leaf["advances"], leaves["P30"]["advances"] + 2)
        check.assertEqual(leaf["progress"], later.occurred_at)
        check.assertEqual(view["progress"]["P30"], later.occurred_at)
        check.assertEqual(leaf["call"], dict(sequence=call.sequence, task_id="descuento-operativo",
                                             task_version=call.data["task_version"], version=1))
        with editing(key) as locked:
            hidden = append(locked, event, kind="market.publish", actor_id="Vega",
                            reason="Otra convocatoria aún oculta",
                            data=dict(call.data, task_id="otra", visible_from=view["cut"] + 2))
            visible = append(locked, event, kind="handoff.progress", actor_id="Vega",
                             reason="Avance en el corte de publicación", data=dict(note="Tercer avance"))
        check.assertEqual(discount(overview(key, user=admin, until=hidden.sequence))["call"], leaf["call"])
        leaf = discount(overview(key, user=admin))
        check.assertEqual(leaf["call"]["sequence"], hidden.sequence)
        check.assertEqual(visible.sequence, hidden.data["visible_from"])
        check.assertEqual(leaf["progress"], visible.occurred_at)
        new = record_version(project_id=key, question_id="P30", event_id=uuid4().hex, version=2,
                             text="¿Sigue vigente el descuento?", author_id="Sol", origin="Ensayo",
                             reason="Cambio de versión", rule_id=project.root.rule_id,
                             rule_version=project.root.rule_version)
        changed = reopen(key, user=admin, previous_event=event, event_id=new.pk, reason="Cambio de versión")
        prior = overview(key, user=admin, until=changed.sequence - 1)
        check.assertEqual(discount(prior)["state"], "sin_propuestas")
        # La revisión queda pendiente hasta que se declara atómica de nuevo.
        pending = overview(key, user=admin)["operational"]
        check.assertNotIn("P30", [item["question"] for item in pending["leaves"]])
        node = snapshot(key).nodes["P30"]
        selected, _ = rondas.simulate_proposals(key, new.pk, version=2)
        opening = rondas.simulate_reveal(key, new.pk, version=2)
        estructura.decide(key, new.pk, actor_id="Equipo de ensayo", selected=selected, scope=node["scope"],
                          closure_criteria=node["closure_criteria"], dissent=[], reason="Una sola tarifa",
                          assessment=dict(bounded=True, independent_check=True, little_gain=True))
        leaf = discount(overview(key, user=admin))
        check.assertEqual((leaf["version"], leaf["state"]), (2, "sin_convocatoria"))
        check.assertIsNone(leaf["progress"])
        check.assertIsNone(leaf["call"])
        check.assertEqual((leaf["advances"], leaf["proposals"]), (0, 0))
        times = overview(key, user=admin)["operational"]["times"]["versions"]["P30"]
        check.assertEqual(times["version"], 2)
        check.assertEqual(times["proposal"]["sequence"], selected)
        check.assertEqual(times["reveal"]["sequence"], opening.sequence)
        check.assertIsNone(times["division"])
        check.assertIsNone(times["reservation"])
        check.assertEqual(prior["operational"]["times"], reading["times"])
        transaction.set_rollback(True)
    check.assertEqual(overview(key, user=admin)["operational"], reading)


def check_leaf_call_visibility(project, admin):
    """T048. La plaza de una hoja cuenta desde su publicación, con o sin lote diferido."""
    from servidor.administracion.actividad import feed
    from servidor.administracion.observatorio import _version_times, overview, task_usage
    from servidor.agentes import mercado
    from servidor.agentes.contrato import Rejected
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import snapshot

    key = project.pk
    graph = snapshot(key)
    event = graph.nodes["P30"]["event_id"]
    other = graph.nodes["P31"]["event_id"]
    before = _version_times(graph, timeline(key))
    check.assertIsNone(before["versions"]["P30"]["reservation"])
    check.assertIsNone(before["versions"]["P31"]["reservation"])
    session = mercado.Session("Sol", "ses-sol", frozenset({"costes"}), 10, 100)
    # J29 exige clave de hoja y visible_from para una reserva nueva. T048
    # conserva la lectura de movimientos anteriores sin reabrir la oferta.
    with transaction.atomic():
        with editing(key) as locked:
            call = append(locked, event, kind="market.publish", actor_id="Vega",
                          reason="Hoja publicada sin lote",
                          data=dict(question_id="P30", event_id=event, task_id="inmediata", task_version="t1",
                                    target_version="V1", role="check", skill="costes", slots=1, priority=1,
                                    estimated_minutes=5, estimated_tokens=90, leaf_cut=graph.cut))
        def reject_unpublished(task_id):
            previous = timeline(key).last()
            with check.assertRaises(Rejected) as denied:
                mercado.reserve_task(key, session=session, task_id=task_id, role="check",
                                     task_version="t1", slot_id="slot_1", now=10)
            check.assertEqual(denied.exception.error["code"], "task_no_longer_open")
            check.assertEqual(denied.exception.error["next_op"], "explore")
            check.assertEqual(timeline(key).last(), previous)
            check.assertFalse(timeline(key).filter(kind="market.reserve", data__task_id=task_id).exists())

        reject_unpublished("inmediata")
        # Aislar la falta de visible_from incluso si la clave es la correcta.
        with transaction.atomic():
            uid = mercado._leaf_id(key, "P30")
            with editing(key) as locked:
                append(locked, event, kind="market.publish", actor_id="Vega",
                       reason="Convocatoria sin corte de visibilidad", data=dict(call.data, task_id=uid))
            reject_unpublished(uid)
            transaction.set_rollback(True)
        with editing(key) as locked:
            historical = append(locked, event, kind="market.reserve", actor_id="Sol",
                                reason="Plaza histórica de una convocatoria sin lote",
                                data=dict(task_id="inmediata", task_version="t1", reservation_id="plaza-historica"))
        check.assertNotIn("visible_from", call.data)
        check.assertEqual(historical.sequence, call.sequence + 1)
        times = _version_times(snapshot(key), timeline(key))
        check.assertEqual(times["versions"]["P30"]["reservation"]["sequence"], historical.sequence)
        check.assertEqual(times["measured"]["reservation"], before["measured"]["reservation"] + 1)
        transaction.set_rollback(True)
    check.assertEqual(_version_times(graph, timeline(key)), before)

    with transaction.atomic():
        call = _publish_live_task(key, admin, graph)
        task = call.data
        check.assertEqual((call.event_id, task["question_id"], task["role"]), (event, "P30", "check"))
        check.assertEqual(call.sequence, graph.cut + 1)
        check.assertEqual(task["visible_from"], call.sequence)
        check.assertEqual(task["task_id"], mercado._leaf_id(key, "P30"))
        request = dict(session=session, task_id=task["task_id"], role=task["role"], task_version=task["task_version"],
                       slot_id="slot_1", now=10)
        receipt = mercado.reserve_task(key, **request)
        lease = timeline(key).last()
        check.assertEqual(lease.data["reservation_id"], receipt["reservation_id"])
        check.assertEqual(mercado.reserve_task(key, **request), receipt)
        check.assertEqual(timeline(key).last().sequence, lease.sequence)
        prior = _tracking_at(project, admin, graph.cut)
        activity = next(s["activity"] for s in prior["steps"] if s["event_id"] == event)
        for cut, occupied, action, role in (
                (call.sequence, 0, "await_reservation", "Participantes"),
                (lease.sequence, 1, "await_result", "Titulares de las plazas")):
            usage = task_usage(key, task["task_id"], task["task_version"], user=admin, until=cut)
            check.assertEqual(usage["unreported_reservations"], occupied)
            report = _tracking_at(project, admin, cut)
            step = next(item for item in report["steps"] if item["event_id"] == event)
            check.assertEqual((step["phase"], step["action"], step["responsible"]), ("atomic", action, role))
            check.assertEqual(step["activity"], activity)
            check.assertEqual(step["offers"], dict(published=1, occupied=occupied, free=1 - occupied))
            check.assertEqual(report["coverage"]["unreported_reservations"], occupied)
            check.assertIsNone(report["measured_tokens"])
        after = _version_times(snapshot(key), timeline(key))
        check.assertEqual(after["versions"]["P30"]["reservation"]["sequence"], lease.sequence)
        check.assertEqual(after["measured"]["reservation"], before["measured"]["reservation"] + 1)
        leaf = next(item for item in overview(key, user=admin)["operational"]["leaves"]
                    if item["question"] == "P30")
        check.assertEqual(leaf["call"]["sequence"], call.sequence)
        # Eventos sintéticos solo para el filtro de hitos de la rama bloqueada.
        with editing(key) as locked:
            deferred = append(locked, other, kind="market.publish", actor_id="Vega",
                              reason="Lote todavía invisible",
                              data=dict(question_id="P31", task_id="diferida", task_version="t1",
                                        leaf_cut=graph.cut, visible_from=lease.sequence + 3))
            early = append(locked, other, kind="market.reserve", actor_id="Vega",
                           reason="Plaza anterior a la visibilidad",
                           data=dict(task_id="diferida", task_version="t1", reservation_id="plaza-temprana"))
        check.assertLess(early.sequence, deferred.data["visible_from"])
        # J30. El panel vivo aplica la misma visibilidad que el seguimiento.
        for scope in (None, "P31"):
            shown = feed(project, early.sequence, scope)
            check.assertFalse({deferred.sequence, early.sequence} & {e["orden"] for e in shown})
            check.assertFalse({"plaza-temprana", "diferida:t1"} & {
                a["clave"] for e in shown for a in e.get("apuntes", [])})
        # El lote sigue oculto. La próxima acción se explica por los insumos de cada rama.
        hidden = _tracking_at(project, admin, deferred.sequence)
        branches = {s["question_id"]: s for s in hidden["steps"]}
        check.assertEqual(branches["P31"]["offers"], dict(published=0, occupied=0, free=0))
        check.assertEqual((branches["P17"]["action"], branches["P17"]["responsible"]),
                          ("review_request", "Administración"))
        for question in ("P23", "P31"):
            branch = branches[question]
            check.assertEqual((branch["condition"], branch["action"], branch["responsible"]),
                              ("blocked", "complete_requirements", "Participantes"))
            check.assertIn("P17", branch["next"])
            check.assertEqual("P30" in branch["next"], question == "P31")
        check.assertIsNone(task_usage(key, "diferida", "t1", user=admin, until=early.sequence))
        check.assertIsNone(_version_times(snapshot(key), timeline(key))["versions"]["P31"]["reservation"])
        with editing(key) as locked:
            late = append(locked, other, kind="market.reserve", actor_id="Vega",
                          reason="Plaza ya visible",
                          data=dict(task_id="diferida", task_version="t1", reservation_id="plaza-tardia"))
        check.assertEqual(late.sequence, deferred.data["visible_from"])
        for scope in (None, "P31"):
            shown = {e["orden"]: e for e in feed(project, late.sequence, scope)}
            check.assertFalse({deferred.sequence, early.sequence} & set(shown))
            check.assertEqual([a["clave"] for a in shown[late.sequence]["apuntes"]], [f"plaza-{late.sequence}"])
            slots = {}
            for e in shown.values():
                for a in e.get("apuntes", []):
                    if a["clase"] == "reserva":
                        slots[a["clave"]] = not a.get("retirar")
            check.assertNotIn("plaza-temprana", slots)
            check.assertNotIn(f"plaza-{early.sequence}", slots)
            check.assertNotIn("plaza-tardia", slots)
            check.assertTrue(slots[f"plaza-{late.sequence}"])
        final = _version_times(snapshot(key), timeline(key))
        check.assertEqual(final["versions"]["P31"]["reservation"]["sequence"], late.sequence)
        check.assertEqual(final["versions"]["P30"]["reservation"], after["versions"]["P30"]["reservation"])
        check.assertEqual(final["measured"]["reservation"], before["measured"]["reservation"] + 2)
        transaction.set_rollback(True)
    check.assertEqual(_version_times(graph, timeline(key)), before)


def _publish_live_task(key, admin, graph):
    from servidor.agentes import mercado

    event = graph.nodes["P30"]["event_id"]
    calls = mercado.publish_trial_tasks(key, user=admin, cut=graph.cut,
                                       work={event: mercado.LeafWork("costes", 5, 90)})
    return calls["P30"]


def check_version_times(project, admin, browser, *, page=None):
    """Hitos del panel por versión, incluidas las preguntas que aún no son hojas."""
    import json
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import AnonymousUser
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from django.urls import reverse
    from servidor import portal
    from servidor.administracion.actividad import feed
    from servidor.administracion.observatorio import _version_times, operational_status, overview
    from servidor.agentes import mercado
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import snapshot

    key = project.pk
    graph = snapshot(key)
    rows = timeline(key)
    view = overview(key, user=admin, since=0)
    check.assertEqual(operational_status(graph, user=admin), view["operational"])
    group = next(g for g in view["causes"] if g["origin"] == "P17")
    check.assertEqual(len(group["branches"]), 2)
    current = view["operational"]
    check.assertEqual((current["confirmed"], current["provisional"]), ([], []))
    times = current["times"]
    with CaptureQueriesContext(connection) as queries:
        check.assertEqual(_version_times(graph, rows), times)
    check.assertEqual(len(queries), 1)
    check.assertEqual(times["questions"], 5)
    check.assertEqual(times["measured"], dict(proposal=5, reveal=5, division=1, reservation=0))
    check.assertEqual(set(times["versions"]), set(graph.nodes))

    def at(cut):
        return operational_status(snapshot(key, until=cut), user=admin)["times"]

    split = rows.get(kind="tree.decision", data__decision="split")
    check.assertEqual(at(split.sequence - 1)["questions"], 1)
    check.assertIsNone(at(split.sequence - 1)["versions"]["P1"]["division"])
    check.assertEqual(at(split.sequence)["measured"], dict(proposal=1, reveal=1, division=1, reservation=0))
    for q, item in times["versions"].items():
        history = rows.filter(event_id=graph.nodes[q]["event_id"])
        start = history.get(kind="round.start").occurred_at
        check.assertEqual(item["start"], start)
        for name, kind in (("proposal", "round.initial"), ("reveal", "round.reveal"),
                           ("division", "tree.decision")):
            if name == "division" and q != "P1":
                check.assertIsNone(item[name])
                continue
            first = history.filter(kind=kind).first()
            check.assertEqual(item[name], dict(sequence=first.sequence, at=first.occurred_at,
                                               seconds=(first.occurred_at - start).total_seconds()))

    with transaction.atomic():
        for who in (AnonymousUser(), get_user_model().objects.create_user(username="sin-tiempos")):
            with check.assertRaises(PermissionDenied):
                operational_status(graph, user=who)
            with check.assertRaises(PermissionDenied):
                overview(key, user=who)
        call = _publish_live_task(key, admin, graph)
        task = call.data
        url = reverse("control", args=[key])
        estimate_key = f'{task["task_id"]}:{task["task_version"]}'
        # Oráculo independiente de feed. Un lote con visible_from posterior
        # entrega su estimación en ese corte, nunca en la secuencia original.
        opening = task.get("visible_from")
        if not (type(opening) is int and opening > call.sequence):
            opening = call.sequence

        def panel(code):
            response = browser.get(url, {"pregunta": code})
            check.assertEqual(response.status_code, 200)
            html = response.content.decode()
            cut = rows.last().sequence
            doc = parse_html(html)
            events = _check_live_wiring(doc, cut=cut, branch=code)
            # La rama se contrasta con su propio feed, no con un filtrado del global.
            check.assertEqual(events, _as_json(feed(key, cut, code)))
            # Reservar y liberar la plaza no resuelve las dependencias de P31.
            leaf = next(row for row in current["leaves"] if row["question"] == code)
            pending = json.loads(one(doc, "actividad-pendientes").children[0])
            check.assertCountEqual(pending, set(leaf["missing"]) | set(leaf["pending"]))
            check.assertCountEqual(pending, {"P31": ["P17", "P30"], "P17": ["P17"], "P30": []}[code])
            return html, {e["orden"]: e for e in events}

        def estimates(events):
            return [(orden, a) for orden, e in events.items() for a in e.get("apuntes", [])
                    if a["clase"] == "estimacion" and a["clave"] == estimate_key]

        def check_estimate(events):
            (orden, estimate), = estimates(events)
            check.assertEqual((orden, estimate["valor"], estimate["unidad"]), (opening, 90, "tokens"))

        published_cut = rows.last().sequence
        # H04 afecta a P17 y a P31. P30 bloquea P31 sin solicitar ayuda.
        by_code = {leaf["question"]: leaf for leaf in current["leaves"]}
        check.assertEqual(by_code["P31"]["pending"], ["P17"])
        check.assertCountEqual(by_code["P31"]["missing"], ["P17", "P30"])
        check.assertEqual(by_code["P17"]["missing"], [])
        panel("P17")
        before_html, before_feed = panel("P30")
        if opening <= published_cut:
            check_estimate(before_feed)
        else:
            check.assertEqual(estimates(before_feed), [])
            check.assertNotIn(call.sequence, before_feed)
        for index, agent in enumerate(("Iris", "Vega")):
            session = mercado.Session(agent, "ses-" + agent, frozenset({"costes"}), 10, 100)
            lease = mercado.reserve_task(key, session=session, task_id=task["task_id"], role=task["role"],
                                         task_version=task["task_version"], slot_id="slot_1", now=10 + index)
            if index == 0:
                first = rows.last()
                occupied_html, occupied = panel("P30")
                # La plaza solo puede reservarse con la tarea ya visible.
                check.assertLessEqual(opening, first.sequence)
                check_estimate(occupied)
                slot, = [a for a in occupied[first.sequence]["apuntes"] if a["clase"] == "reserva"]
                check.assertEqual((slot["clase"], slot["clave"]), ("reserva", f"plaza-{first.sequence}"))
                check.assertNotIn(lease["reservation_id"], occupied_html)
                mercado.release_task(key, session=session, reservation_id=lease["reservation_id"],
                                     reason="Ceder la plaza", now=10)
                released_html, released = panel("P30")
                check.assertNotIn(lease["reservation_id"], released_html)
                withdrawal, = released[rows.last().sequence]["apuntes"]
                check.assertEqual(withdrawal, dict(clase="reserva", clave=slot["clave"], retirar=True))
                check_estimate(released)
                sibling_html, sibling = panel("P31")
                check.assertFalse(set(sibling).intersection({call.sequence, first.sequence, rows.last().sequence}))
                if page is not None:
                    _check_live_browser(page, url, before_html, occupied_html, released_html, sibling_html)
        check.assertEqual(at(first.sequence - 1), times)
        after = at(rows.last().sequence)
        check.assertEqual(after, at(first.sequence))
        check.assertEqual(after["measured"]["reservation"], 1)
        response = browser.post(f"/gestion/p/{key}/", dict(action="status", data={}),
                                content_type="application/json",
                                HTTP_X_CSRFTOKEN=browser.cookies[portal.CSRF_COOKIE_NAME].value)
        check.assertEqual(response.status_code, 200)
        status = response.json()["operational"]["times"]
        check.assertEqual(status["measured"], after["measured"])
        check.assertEqual(status["versions"]["P30"]["reservation"]["sequence"], first.sequence)
        check.assertNotIn(lease["reservation_id"], str(status))
        item = after["versions"]["P30"]
        check.assertEqual(item["reservation"], dict(sequence=first.sequence, at=first.occurred_at,
                                                   seconds=(first.occurred_at - item["start"]).total_seconds()))
        # Al vencer la segunda reserva no hay un market.release. Reasignar
        # esa misma plaza retira el saldo anterior sin duplicar la ocupación.
        second = rows.last().sequence
        next_session = mercado.Session("Sol", "ses-sol", frozenset({"costes"}), 10, 100)
        replacement = mercado.reserve_task(key, session=next_session, task_id=task["task_id"], role=task["role"],
                                            task_version=task["task_version"], slot_id="slot_1",
                                            now=lease["expires_at"])
        third = rows.last().sequence
        for branch in (None, "P30"):
            moves = feed(project, third, branch)
            old, new = moves[-1]["apuntes"]
            check.assertEqual(old, dict(clase="reserva", clave=f"plaza-{second}", retirar=True))
            check.assertEqual((new["clase"], new["clave"], new["valor"]), ("reserva", f"plaza-{third}", 1))
            for private in (lease["reservation_id"], replacement["reservation_id"]):
                check.assertNotIn(private, str(moves))
        # Una nueva estimación de la misma hoja tampoco multiplica plazas.
        revised = mercado.publish_trial_tasks(key, user=admin, cut=third,
                                              work={call.event_id: mercado.LeafWork("costes", 6, 95)})["P30"]
        check.assertEqual(revised.data["task_version"], "t2")
        mercado.reserve_task(key, session=session, task_id=task["task_id"], role=task["role"],
                             task_version="t2", slot_id="slot_1", now=replacement["expires_at"])
        fourth = rows.last().sequence
        for branch in (None, "P30"):
            moves = feed(project, fourth, branch)
            old, new = moves[-1]["apuntes"]
            check.assertEqual(old, dict(clase="reserva", clave=f"plaza-{third}", retirar=True))
            check.assertEqual((new["clase"], new["clave"], new["valor"]), ("reserva", f"plaza-{fourth}", 1))
            check.assertEqual(moves[:-1], feed(project, revised.sequence, branch))
        transaction.set_rollback(True)
    check.assertEqual(operational_status(graph, user=admin), current)
    check_leaf_call_visibility(project, admin)


def _tracking_at(project, admin, cut, *, other=None):
    """La proyección administrativa conserva el mismo corte que observar en el kit."""
    from types import SimpleNamespace
    from django.contrib.auth.models import AnonymousUser
    from django.http import Http404
    from servidor.administracion.actividad import board
    from kit.planificar import execute
    from servidor.administracion.observatorio import overview

    request = SimpleNamespace(session={}, user=admin)
    params = {} if cut is None else {"hasta": str(cut)}
    activity = overview(project.pk, user=admin, since=0, until=cut)
    if other is not None:
        with check.assertRaises(Http404):
            board(request, other, activity, params, [])
    with check.assertRaises(PermissionDenied):
        board(SimpleNamespace(user=AnonymousUser()), project, activity, params, [])
    result = board(request, project, activity, params, [])
    report = result["tracking"]
    _check_live_feed(project, activity, result)
    data = dict(project_id=project.pk)
    if cut is not None:
        data["cut"] = cut
    observed = execute(None, "observar", data, review=False)
    check.assertEqual(report, {k: v for k, v in observed.items() if k != "live_queue"})
    return report


def check_tracking(project, other, admin, condition, *, cut=None):
    from servidor.administracion.observatorio import observe

    report = _tracking_at(project, admin, cut, other=other)
    step, = report["steps"]
    check.assertEqual(step["condition"], condition)
    check.assertTrue(step["next"] and step["reason"] and step["responsible"])
    check.assertEqual(step["activity"]["last"] is not None, condition == "work_recorded")
    check.assertEqual(observe(other.pk)["steps"][0]["condition"], "created")
    return report


def _check_live_feed(project, activity, result):
    """J30. El panel recibe eventos reales del proyecto, ordenados y acotados al corte."""
    import json
    from servidor.administracion.actividad import feed
    from servidor.investigacion.acciones import timeline

    key = str(project.pk)
    cut = activity["cut"]
    events = result["feed"]
    check.assertEqual(result["project_key"], key)
    check.assertEqual(events, feed(project, cut))
    # La clave primaria sigue siendo una entrada compatible.
    check.assertEqual(feed(project.pk, cut), events)
    # json_script debe producir JSON estricto para la instantánea inicial.
    json.dumps(events, allow_nan=False)
    orders = [e["orden"] for e in events]
    check.assertEqual(orders, sorted(set(orders)))
    check.assertTrue(all(e["proyecto"] == key and 0 < e["orden"] <= cut for e in events))
    rows = list(timeline(project.pk).filter(sequence__lte=cut).order_by("sequence")
                .values_list("sequence", "kind", "data"))
    # Oráculo de visibilidad del seguimiento operativo. Una publicación con
    # visible_from posterior aparece en ese corte y sus reservas previas nunca.
    shown, moved, opened, early = set(), {}, {}, set()
    for n, kind, data in rows:
        data = data or {}
        task = None
        if isinstance(data.get("task_id"), str) and data["task_id"].strip() and data.get("task_version") is not None:
            task = (data["task_id"], data["task_version"])
        start = data.get("visible_from")
        if kind == "market.publish":
            start = start if type(start) is int and start > n else n
            if task:
                opened[task] = start
            moved[n] = start
        elif kind == "market.reserve" and task and n < opened.get(task, n):
            early.add(data.get("reservation_id"))
        elif kind in ("market.release", "market.expire") and data.get("reservation_id") in early:
            pass
        elif kind == "market.report" and task and n < opened.get(task, n):
            pass
        else:
            shown.add(n)
    check.assertEqual(set(orders), shown | {p for p in moved.values() if p <= cut})
    for event in events:
        for name in ("ultimaActividad", "fase"):
            check.assertTrue(event[name]["es"].strip() and event[name]["en"].strip())
        check.assertTrue(event["momento"])
        check.assertTrue(event["actor"] is None or event["actor"].strip())
        # El navegador guarda el bloqueo por pregunta. Nunca llega sin ella.
        if "bloqueo" in event:
            check.assertTrue(isinstance(event.get("pregunta"), str) and event["pregunta"].strip())
    by_order = {e["orden"]: e for e in events}
    keys = {(a["clase"], a["clave"]) for e in events for a in e.get("apuntes", [])}
    for hidden in early:
        check.assertNotIn(("reserva", hidden), keys)
    public_slots = {}
    for n, kind, data in rows:
        data = data or {}
        position = moved.get(n, n)
        if position > cut or (kind != "market.publish" and n not in shown):
            continue
        notes = {(a["clase"], a["clave"]): a for a in by_order[position].get("apuntes", [])}
        if kind == "market.reserve" and isinstance(data.get("reservation_id"), str):
            public_slots[data["reservation_id"]] = f"plaza-{n}"
            check.assertIn(("reserva", f"plaza-{n}"), notes)
            check.assertNotIn(("reserva", data["reservation_id"]), keys)
        if kind in ("market.release", "market.expire") and data.get("reservation_id") in public_slots:
            alias = public_slots[data["reservation_id"]]
            check.assertTrue(notes[("reserva", alias)]["retirar"])
        tokens = data.get("estimated_tokens")
        if kind == "market.publish" and isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0:
            note = notes[("estimacion", f'{data.get("task_id")}:{data.get("task_version")}')]
            check.assertEqual((note["valor"], note["unidad"]), (tokens, "tokens"))
        if kind == "tree.requires" and isinstance(data.get("target"), str):
            check.assertEqual(by_order[n]["bloqueo"], data["target"])
    # Cada corte es prefijo del siguiente. Sin esto el navegador no puede
    # continuar ni recuperar cuando una publicación diferida se hace visible.
    for previous in {cut - 1} | {p - 1 for p in moved.values() if p <= cut} | set(moved.values()):
        if 0 <= previous <= cut:
            check.assertEqual(feed(project, previous), [e for e in events if e["orden"] <= previous])
    check.assertEqual(feed(project, 0), [])
    if events:
        check.assertEqual(feed(project, events[0]["orden"]), events[:1])
    _check_live_branches(project, cut)


def _check_branch_orders(key, whole, rama30, rama31):
    """Un mismo corte puede reunir movimientos distintos de ambas ramas."""
    from servidor.investigacion.acciones import timeline

    for row in rama30:
        check.assertTrue(row.get("pregunta") in (None, "P30"))
    for row in rama31:
        check.assertTrue(row.get("pregunta") in (None, "P31"))
    check.assertTrue({e["orden"] for e in rama30} <= {e["orden"] for e in whole})
    check.assertTrue({e["orden"] for e in rama31} <= {e["orden"] for e in whole})
    own30 = {e["orden"] for e in rama30 if e.get("pregunta") == "P30"}
    own31 = {e["orden"] for e in rama31 if e.get("pregunta") == "P31"}
    shared = own30 & own31
    if not shared:
        return
    # Una secuencia pertenece a una sola pregunta. Para compartir su orden
    # debe existir otra publicación aplazada hasta ese mismo corte.
    origins = {order: set() for order in shared}
    rows = timeline(key).filter(sequence__lte=max(shared))
    for n, kind, question, data in rows.values_list("sequence", "kind", "event__question_id", "data"):
        start = (data or {}).get("visible_from") if kind == "market.publish" else None
        order = start if type(start) is int and start > n else n
        if order in origins:
            origins[order].add(question)
    for order, questions in origins.items():
        check.assertTrue({"P30", "P31"} <= questions, (order, questions))


def _check_live_branches(project, cut):
    """J30. Dos ramas del mismo proyecto, retirada de reservas y medición."""
    from django.db import transaction
    from servidor.administracion.actividad import feed
    from servidor.investigacion.acciones import append, editing
    from servidor.investigacion.grafo import snapshot

    nodes = snapshot(project.pk).nodes
    if "P30" not in nodes or "P31" not in nodes:
        return
    _check_branch_orders(project.pk, feed(project, cut), feed(project, cut, "P30"), feed(project, cut, "P31"))
    with transaction.atomic():
        event = nodes["P30"]["event_id"]
        with editing(project.pk) as locked:
            reserve = append(locked, event, kind="market.reserve", actor_id="Vega",
                             reason="Plaza de prueba", data=dict(reservation_id="plaza-j30"))
            release = append(locked, event, kind="market.release", actor_id="Vega",
                             reason="Retirada de prueba", data=dict(reservation_id="plaza-j30"))
            report = append(locked, event, kind="market.report", actor_id="Vega",
                            reason="Medición de prueba",
                            data=dict(task_id="tarea-j30", task_version="t1", tokens=120, complete=True))
        scoped = feed(project, report.sequence, "P30")
        by_order = {e["orden"]: e for e in scoped}
        reserve_note = by_order[reserve.sequence]["apuntes"][0]
        alias = f"plaza-{reserve.sequence}"
        check.assertNotIn("plaza-j30", str(scoped))
        check.assertEqual((reserve_note["clase"], reserve_note["clave"]), ("reserva", alias))
        release_note = by_order[release.sequence]["apuntes"][0]
        check.assertEqual((release_note["clase"], release_note["clave"], release_note["retirar"]),
                          ("reserva", alias, True))
        measure = by_order[report.sequence]["apuntes"][0]
        check.assertEqual((measure["clase"], measure["clave"], measure["valor"],
                           measure["unidad"], measure["completa"]),
                          ("medida", "tarea-j30:t1", 120, "tokens", True))
        other = feed(project, report.sequence, "P31")
        check.assertFalse(any(a.get("clave") == alias for e in other for a in e.get("apuntes", [])))
        _check_deferred_lot(project, nodes, report.sequence)
        transaction.set_rollback(True)


def _check_deferred_lot(project, nodes, start):
    """J30. Lote diferido de P31 que se hace visible con un avance de P30."""
    from servidor.administracion.actividad import feed
    from servidor.investigacion.acciones import append, editing

    def claves(events):
        return {(a["clase"], a["clave"]) for e in events for a in e.get("apuntes", [])}

    estimate = ("estimacion", "lote-j30:t1")
    with editing(project.pk) as locked:
        lot = append(locked, nodes["P31"]["event_id"], kind="market.publish", actor_id="Vega",
                     reason="Lote diferido", data=dict(question_id="P31", task_id="lote-j30", task_version="t1",
                                                       estimated_tokens=70, visible_from=start + 4))
        early = append(locked, nodes["P31"]["event_id"], kind="market.reserve", actor_id="Vega",
                       reason="Plaza anticipada", data=dict(task_id="lote-j30", task_version="t1",
                                                            reservation_id="plaza-lote-temprana"))
        dropped = append(locked, nodes["P31"]["event_id"], kind="market.release", actor_id="Vega",
                         reason="Retirada anticipada", data=dict(reservation_id="plaza-lote-temprana"))
        opening = append(locked, nodes["P30"]["event_id"], kind="handoff.progress", actor_id="Vega",
                         reason="Corte de visibilidad", data=dict(note="Visibilidad del lote"))
        late = append(locked, nodes["P31"]["event_id"], kind="market.reserve", actor_id="Vega",
                      reason="Plaza visible", data=dict(task_id="lote-j30", task_version="t1",
                                                        reservation_id="plaza-lote"))
    # Publicación, reserva anticipada, liberación y apertura son consecutivas;
    # la apertura coincide exactamente con el corte de visibilidad declarado.
    check.assertEqual([m.sequence for m in (lot, early, dropped, opening, late)],
                      list(range(start + 1, start + 6)))
    check.assertEqual((lot.sequence, opening.sequence), (start + 1, lot.data["visible_from"]))
    early_slot = ("reserva", f"plaza-{early.sequence}")
    late_slot = ("reserva", f"plaza-{late.sequence}")
    hidden = {lot.sequence, early.sequence, dropped.sequence}
    # Antes del corte de visibilidad nada del lote llega al panel, en ninguna rama.
    for scope in (None, "P30", "P31"):
        before = feed(project, dropped.sequence, scope)
        check.assertFalse(hidden & {e["orden"] for e in before})
        check.assertFalse({estimate, early_slot} & claves(before))
    # Al hacerse visible, la estimación llega en el orden de visibilidad.
    whole = {e["orden"]: e for e in feed(project, late.sequence)}
    check.assertFalse(hidden & set(whole))
    shared = whole[opening.sequence]
    check.assertEqual((shared["pregunta"], shared["ultimaActividad"]["es"]), ("P30", "Avance registrado"))
    check.assertIn(estimate, claves([shared]))
    branch = {e["orden"]: e for e in feed(project, late.sequence, "P31")}
    check.assertFalse(hidden & set(branch))
    alone = branch[opening.sequence]
    check.assertEqual((alone["pregunta"], alone["ultimaActividad"]["es"], alone["momento"]),
                      ("P31", "Tarea publicada", opening.occurred_at.isoformat()))
    note, = alone["apuntes"]
    check.assertEqual((note["clase"], note["clave"], note["valor"], note["unidad"]), (*estimate, 70, "tokens"))
    rama30 = {e["orden"]: e for e in feed(project, late.sequence, "P30")}
    _check_branch_orders(project.pk, whole.values(), rama30.values(), branch.values())
    check.assertEqual({n for n in rama30 if n > start}, {opening.sequence})
    check.assertEqual({n for n in branch if n > start}, {opening.sequence, late.sequence})
    check.assertEqual(rama30[opening.sequence]["ultimaActividad"]["es"], "Avance registrado")
    check.assertEqual(rama30[opening.sequence]["pregunta"], "P30")
    check.assertFalse({estimate, early_slot, late_slot} & claves(rama30.values()))
    # Tres representaciones del mismo corte compartido. Filtrar el global
    # por pregunta no reproduce ninguna rama: perdería la publicación de P31
    # y atribuiría a P30 la estimación de 70 tokens.
    filtered31 = [e for o, e in sorted(whole.items()) if e.get("pregunta") in (None, "P31")]
    filtered30 = [e for o, e in sorted(whole.items()) if e.get("pregunta") in (None, "P30")]
    check.assertNotIn(opening.sequence, {e["orden"] for e in filtered31})
    check.assertNotEqual(filtered31, [e for o, e in sorted(branch.items())])
    check.assertIn(estimate, claves([e for e in filtered30 if e["orden"] == opening.sequence]))
    check.assertNotEqual(filtered30, [e for o, e in sorted(rama30.items())])
    for scope, events in ((None, whole), ("P31", branch)):
        check.assertNotIn("plaza-lote", str(events))
        check.assertIn(late_slot, claves(events.values()))
        check.assertNotIn(early_slot, claves(events.values()))
        # Prefijo estable en cada corte: continuación y recuperación coinciden.
        for cut in range(start, late.sequence + 1):
            check.assertEqual(feed(project, cut, scope), [e for o, e in sorted(events.items()) if o <= cut])


def _check_live_wiring(doc, cut=None, *, branch=None):
    """J30. El panel vivo carga el módulo local y su instantánea inicial, sin recargar."""
    import json

    region = one(doc, "actividad-viva")
    key = json.loads(one(doc, "actividad-proyecto").children[0])
    current = json.loads(one(doc, "actividad-corte").children[0])
    events = json.loads(one(doc, "actividad-feed").children[0])
    rama = json.loads(one(doc, "actividad-pregunta").children[0])
    check.assertEqual(rama, branch)
    check.assertEqual(dict(region.attributes)["data-pregunta"], rama or "")
    action = json.loads(one(doc, "actividad-accion").children[0])
    check.assertTrue(action is None or (isinstance(action, str) and action.strip()))
    pending = json.loads(one(doc, "actividad-pendientes").children[0])
    check.assertTrue(pending is None or (isinstance(pending, list) and
                     all(isinstance(code, str) and code.strip() for code in pending)))
    if branch:
        check.assertTrue(action)
        check.assertTrue(any(e.get("pregunta") == branch for e in events))
        check.assertTrue(all(e.get("pregunta") in (None, branch) for e in events))
    if cut is not None:
        check.assertEqual(current, cut)
    check.assertEqual(dict(region.attributes)["data-proyecto"], key)
    check.assertTrue(isinstance(key, str) and key)
    check.assertTrue(events)
    orders = [e["orden"] for e in events]
    check.assertEqual(orders, sorted(set(orders)))
    check.assertTrue(all(e["proyecto"] == key and 0 < e["orden"] <= current for e in events))
    # Las celdas llegan vacías. Solo el módulo escribe en sus nodos Text.
    check.assertTrue(all(not n.children for n in elements(region, "dd")))
    check.assertEqual([dict(n.attributes)["data-actividad"] for n in elements(region, "dd")],
                      ["ultimaActividad", "pregunta", "fase", "bloqueo", "proximaAccion",
                       "actor", "momento", "reservas", "estimaciones", "medidas", "incompletas"])
    check.assertTrue(any(elements(region, role="status")))
    check.assertIn("LaHordaActividad", doc)
    # Comprobar enlaces renderizados del nodo, no fragmentos de código JS.
    choices = [dict(a.attributes) for a in elements(region, "a")]
    check.assertEqual([a["data-question"] for a in choices if a.get("aria-current") == "true"],
                      [branch or ""])
    check.assertTrue({"", "P30", "P31"} <= {a["data-question"] for a in choices})
    for choice in choices:
        href = urlsplit(choice["href"])
        check.assertEqual(href.fragment, "actividad-viva")
        check.assertEqual(choice["aria-controls"], href.fragment)
        check.assertEqual(parse_qs(href.query).get("pregunta", [""]), [choice["data-question"]])
    return events


def _check_branch_blocking(page):
    """J30. El bloqueo se conserva por pregunta y se proyecta el de la vigente.

    P30 con dependencia, P31 sin dependencia y regreso a P30, por continuación
    incremental, por recuperación completa sobre el resumen anterior y desde
    cero. Usa el módulo que ya cargó el panel, sin red.
    """
    result = page.evaluate("""() => {
        const api = LaHordaActividad;
        const p = "proyecto-bloqueo";
        const ev = (orden, pregunta, extra = {}) => ({
            proyecto: p, orden, pregunta, actor: null,
            ultimaActividad: {es: "Movimiento", en: "Movement"},
            fase: {es: "estructura", en: "structure"},
            momento: "2030-01-01T00:00:0" + orden + "+00:00", ...extra});
        const eventos = [ev(1, "P30", {bloqueo: "P17"}), ev(2, "P31"), ev(3, "P30"),
                         ev(4, "P31"), ev(5, "P30", {bloqueo: null}), ev(6, "P31")];
        const hasta = corte => eventos.filter(e => e.orden <= corte);
        const vista = r => [r.corte, r.pregunta, r.bloqueo,
                            api.presentar({estado: "vivo", resumen: r}, "es").bloqueo];
        const incremental = [], recuperada = [], desdeCero = [], derivada = [];
        let anterior = null;
        for (let corte = 1; corte <= eventos.length; corte++) {
            const previo = anterior;
            anterior = previo === null
                ? api.instantanea(p, corte, hasta(corte)).resolver(p, null, null)
                : api.continuacion(p, corte - 1, corte, eventos.filter(e => e.orden === corte))
                    .resolver(p, corte - 1, previo);
            incremental.push(vista(anterior));
            recuperada.push(vista(previo === null ? anterior
                : api.instantanea(p, corte, hasta(corte)).resolver(p, null, previo)));
            desdeCero.push(vista(api.instantanea(p, corte, hasta(corte)).resolver(p, null, null)));
            derivada.push(vista(api.derivar(p, corte, eventos)));
        }
        // Un corte que difiere solo en el bloqueo de la rama oculta no
        // puede pasar por recuperación del resumen visible de P31.
        const enP31 = api.instantanea(p, 2, hasta(2)).resolver(p, null, null);
        const alterado = [ev(1, "P30"), ...hasta(3).slice(1)];
        let rechazo = false;
        try {
            api.instantanea(p, 3, alterado).resolver(p, null, enP31);
        } catch (error) {
            rechazo = error instanceof api.CorteInvalido;
        }
        // Los movimientos generales no identifican la selección. Ni siquiera
        // dos resúmenes idénticos permiten continuar una rama sobre otra.
        const general = {proyecto: p, orden: 1, ultimaActividad: "Inicio"};
        const base = api.instantanea(p, 1, [general], "P30").resolver(p, null, null);
        const ajenos = [
            api.continuacion(p, 1, 2, [ev(2, "P31")], "P31"),
            api.instantanea(p, 2, [general, ev(2, "P31")], "P31"),
            api.instantanea(p, 1, [general]),
        ].map(tramo => {
            try {
                tramo.resolver(p, 1, base);
                return false;
            } catch (error) {
                return error instanceof api.CorteInvalido;
            }
        });
        const propia = api.continuacion(p, 1, 2, [ev(2, "P30")], "P30").resolver(p, 1, base);
        const par = {es: "Pregunta", en: "Question"};
        const traducida = api.derivar(p, 3, [
            ev(1, par, {bloqueo: "P17"}), ev(2, "P31"), ev(3, {...par})
        ]);
        return {incremental, recuperada, desdeCero, derivada, rechazo, ajenos,
                propia: vista(propia), bloqueo: traducida.bloqueo};
    }""")
    expected = [[1, "P30", "P17", "P17"], [2, "P31", None, "—"], [3, "P30", "P17", "P17"],
                [4, "P31", None, "—"], [5, "P30", None, "—"], [6, "P31", None, "—"]]
    for name in ("incremental", "recuperada", "desdeCero", "derivada"):
        check.assertEqual(result[name], expected, name)
    check.assertTrue(result["rechazo"])
    check.assertEqual(result["ajenos"], [True, True, True])
    check.assertEqual(result["propia"], [2, "P30", None, "—"])
    check.assertEqual(result["bloqueo"], "P17")


def _wait_live(page, state, branch="P30", *, slots=None, timeout=4000):
    page.wait_for_function("""([state, branch, slots]) => {
        const panel = document.getElementById("actividad-viva");
        const expected = LaHordaActividad.presentar({estado: state}, document.documentElement.lang);
        const active = panel.querySelectorAll('[data-ramas] a[aria-current="true"]');
        return panel.dataset.pregunta === branch &&
            active.length === 1 && active[0].dataset.question === branch &&
            panel.querySelector('[data-actividad="pregunta"]').textContent === branch &&
            panel.querySelector('[data-actividad="estado"]').textContent === expected.estado &&
            (slots === null || panel.querySelector('[data-actividad="reservas"]').textContent.includes(slots));
    }""", arg=[state, branch, slots], timeout=timeout)


def check_live_transport(project, admin, page, live_server_url):
    """J30. Recorrido HTTP sin interceptar peticiones ni simular respuestas.

    Usar una instancia nueva del proyecto de check_version_times en una
    base de pruebas desechable de LiveServerTestCase y una Page síncrona
    aislada ya autenticada como admin. El servidor debe ver los movimientos
    confirmados y el caso de prueba se encarga de limpiar su propia base.
    """
    from django.urls import reverse

    check.assertTrue(transaction.get_autocommit(), "El servidor necesita ver cada movimiento confirmado")
    key = project.pk
    url = urljoin(live_server_url, reverse("control", args=[key])) + "?pregunta=P30"
    documents, reads = [], []

    def observe(response):
        request = response.request
        if request.is_navigation_request() and request.frame == page.main_frame:
            documents.append(response.url)
        elif request.resource_type == "fetch" and response.ok and request.method == "GET":
            target = urlsplit(response.url)
            if target.path == urlsplit(url).path and target.netloc == urlsplit(url).netloc:
                reads.append(parse_qs(target.query).get("pregunta"))

    page.on("response", observe)
    try:
        page.goto(url, wait_until="domcontentloaded")
        _check_live_movements(key, admin, page)
        check.assertEqual(page.url, url)
        check.assertEqual(documents, [url])
        # GET inicial, reserva y recuperación de P30. Después, selección de
        # P31 y regreso a P30 en el mismo documento. Se admiten más sondeos.
        check.assertIn(["P31"], reads)
        sibling = reads.index(["P31"])
        check.assertGreaterEqual(reads[:sibling].count(["P30"]), 3)
        check.assertIn(["P30"], reads[sibling + 1:])
    finally:
        page.remove_listener("response", observe)
        # Detener el sondeo antes de que se limpie la base de la prueba.
        if not page.is_closed():
            page.evaluate("window.dispatchEvent(new Event('pagehide'))")


def _check_live_movements(key, admin, page):
    from servidor.agentes import mercado
    from servidor.investigacion.grafo import snapshot

    _wait_live(page, "vivo", slots="—", timeout=12000)
    _check_branch_blocking(page)
    panel = page.query_selector("#actividad-viva")
    check.assertEqual(panel.get_attribute("data-proyecto"), str(key))
    blocking = panel.query_selector('[data-actividad="bloqueo"]')
    check.assertEqual(blocking.text_content(), "—")
    task = _publish_live_task(key, admin, snapshot(key)).data
    session = mercado.Session("Iris", "ses-Iris", frozenset({"costes"}), 10, 100)
    lease = mercado.reserve_task(key, session=session, task_id=task["task_id"], role=task["role"],
                                 task_version=task["task_version"], slot_id="slot_1", now=10)
    # El sondeo periódico debe descubrir la reserva sin forzar un evento online.
    _wait_live(page, "vivo", slots="1 plaza", timeout=12000)
    check.assertIn("90 tokens", panel.query_selector('[data-actividad="estimaciones"]').text_content())
    page.context.set_offline(True)
    try:
        _wait_live(page, "desconectado", slots="1 plaza", timeout=12000)
        mercado.release_task(key, session=session, reservation_id=lease["reservation_id"],
                             reason="Ceder la plaza", now=10)
    finally:
        page.context.set_offline(False)
    _wait_live(page, "vivo", slots="—", timeout=12000)
    page.locator("#actividad-viva summary").click()
    page.locator('#actividad-viva a[data-question="P31"]').click()
    _wait_live(page, "vivo", "P31", timeout=12000)
    check.assertEqual(parse_qs(urlsplit(page.url).query)["pregunta"], ["P31"])
    check.assertNotIn("90 tokens", panel.query_selector('[data-actividad="estimaciones"]').text_content())
    check.assertCountEqual(blocking.text_content().split(" · "), ["P17", "P30"])
    page.evaluate("history.back()")
    _wait_live(page, "vivo", slots="—", timeout=12000)
    check.assertIn("90 tokens", panel.query_selector('[data-actividad="estimaciones"]').text_content())
    check.assertEqual(blocking.text_content(), "—")
    check.assertTrue(panel.evaluate("node => node === document.getElementById('actividad-viva')"))


def _check_live_browser(page, url, before, occupied, released, sibling):
    """J30. Pasar una Page síncrona de Playwright a check_version_times(page=...).

    Una página aislada reproduce los GET de Django sin servidor de red.
    El navegador ejecuta el módulo y el adaptador incluidos en control.html.
    """
    import json

    origin = "https://panel.invalid"
    documents = []
    responses = {"P30": occupied, "P31": sibling}

    def respond(route):
        request = route.request
        target = urlsplit(request.url)
        if target.netloc != "panel.invalid" or target.path != url or request.method != "GET":
            return route.abort()
        if request.is_navigation_request():
            documents.append(request.url)
            html = before
        else:
            code, = parse_qs(target.query)["pregunta"]
            html = responses[code]
        if html is None:
            return route.abort()
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

    def reconnect(html, state):
        responses["P30"] = html
        page.evaluate("window.dispatchEvent(new Event('online'))")
        _wait_live(page, state)

    def check_action(html):
        doc = parse_html(html)
        action = json.loads(one(doc, "actividad-accion").children[0])
        check.assertEqual(page.locator('#actividad-viva [data-actividad="proximaAccion"]').text_content(),
                          action)
        pending = json.loads(one(doc, "actividad-pendientes").children[0])
        check.assertEqual(page.locator('#actividad-viva [data-actividad="bloqueo"]').text_content(),
                          " · ".join(pending) or "—")

    def hold_response():
        # Retener el cuerpo incluso si el sondeo cancela la lectura.
        page.evaluate("""() => {
            delete window.entregar;
            const fetch = window.fetch.bind(window);
            window.fetch = async (...args) => {
                window.fetch = fetch;
                const html = await (await fetch(...args)).text();
                return {ok: true, text: () => new Promise(resolve => {
                    window.entregar = () => resolve(html);
                })};
            };
            window.dispatchEvent(new Event("online"));
        }""")
        page.wait_for_function("typeof window.entregar === 'function'", timeout=4000)

    page.route("**/*", respond)
    try:
        page.goto(origin + url + "?pregunta=P30", wait_until="domcontentloaded")
        _wait_live(page, "vivo")
        _check_branch_blocking(page)
        slots = page.locator('#actividad-viva [data-actividad="reservas"]')
        check.assertIn("1 plaza", slots.text_content())
        check_action(occupied)
        reconnect(None, "desconectado")
        check.assertIn("1 plaza", slots.text_content())
        # Recuperación por temporizador, sin notificación online del sistema.
        responses["P30"] = occupied
        _wait_live(page, "vivo", slots="1 plaza", timeout=12000)
        reconnect(before, "recuperando")
        check.assertIn("1 plaza", slots.text_content())
        reconnect(sibling, "recuperando")
        check.assertIn("1 plaza", slots.text_content())
        check_action(occupied)
        # Incluso con la cabecera correcta, rechazar un evento de la hermana.
        mixed = page.evaluate("""([own, other]) => {
            const parse = html => new DOMParser().parseFromString(html, "text/html");
            const doc = parse(own);
            const feed = doc.getElementById("actividad-feed");
            const events = JSON.parse(feed.textContent);
            const sibling = JSON.parse(parse(other).getElementById("actividad-feed").textContent);
            const foreign = sibling.find(e => e.pregunta === "P31");
            events[events.length - 1] = {...foreign, orden: events.at(-1).orden};
            feed.textContent = JSON.stringify(events);
            return doc.documentElement.outerHTML;
        }""", [released, sibling])
        reconnect(mixed, "recuperando")
        check.assertIn("1 plaza", slots.text_content())
        wrong_selection = page.evaluate("""html => {
            const doc = new DOMParser().parseFromString(html, "text/html");
            const choices = doc.querySelector("#actividad-viva [data-ramas]");
            choices.querySelector('[data-question="P30"]').removeAttribute("aria-current");
            choices.querySelector('[data-question="P31"]').setAttribute("aria-current", "true");
            return doc.documentElement.outerHTML;
        }""", released)
        reconnect(wrong_selection, "recuperando")
        check.assertIn("1 plaza", slots.text_content())
        check_action(occupied)

        # Una respuesta válida que termina después de perder la conexión no
        # puede retirar la plaza ni marcar la vista como actualizada.
        responses["P30"] = released
        hold_response()
        page.evaluate("""() => {
            window.dispatchEvent(new Event("offline"));
            window.entregar();
        }""")
        _wait_live(page, "desconectado", slots="1 plaza")
        check_action(occupied)
        page.evaluate("""() => {
            window.dispatchEvent(new PageTransitionEvent("pagehide", {persisted: true}));
            window.dispatchEvent(new PageTransitionEvent("pageshow", {persisted: true}));
        }""")
        _wait_live(page, "vivo")
        check.assertEqual(slots.text_content(), "—")
        check_action(released)

        # Retener la lectura de P30 aunque se cancele y entregarla ya en P31.
        hold_response()
        responses["P31"] = released
        page.locator("#actividad-viva summary").click()
        page.locator('#actividad-viva a[data-question="P31"]').click()
        # La primera respuesta de la nueva selección también pertenece a
        # P30. No debe reaparecer ningún dato suyo mientras se reintenta.
        _wait_live(page, "recuperando", "P31")
        for field in ("estimaciones", "proximaAccion", "bloqueo", "ultimaActividad"):
            check.assertEqual(page.locator(f'#actividad-viva [data-actividad="{field}"]').text_content(), "—")
        responses["P31"] = sibling
        page.evaluate("window.dispatchEvent(new Event('online'))")
        _wait_live(page, "vivo", "P31")
        page.evaluate("window.entregar()")
        _wait_live(page, "vivo", "P31")
        check_action(sibling)
        check.assertEqual(parse_qs(urlsplit(page.url).query)["pregunta"], ["P31"])
        # Sin la lista del servidor la respuesta está incompleta. Conservar
        # los dos bloqueos confirmados de P31 hasta una recuperación válida.
        responses["P31"] = page.evaluate("""html => {
            const doc = new DOMParser().parseFromString(html, "text/html");
            doc.getElementById("actividad-pendientes").remove();
            return doc.documentElement.outerHTML;
        }""", sibling)
        page.evaluate("window.dispatchEvent(new Event('online'))")
        _wait_live(page, "recuperando", "P31")
        check_action(sibling)
        responses["P31"] = sibling
        page.evaluate("window.dispatchEvent(new Event('online'))")
        _wait_live(page, "vivo", "P31")
        check_action(sibling)
        page.evaluate("history.back()")
        _wait_live(page, "vivo")
        check.assertEqual(slots.text_content(), "—")
        check_action(released)
        check.assertEqual(documents, [origin + url + "?pregunta=P30"])
    finally:
        page.evaluate("window.dispatchEvent(new Event('pagehide'))")
        page.unroute("**/*", respond)


def board(page):
    doc = parse_html(page)
    section, = elements(doc, "section", id="observatorio")
    return doc, section


def links(container):
    return [dict(a.attributes)["href"] for a in elements(container, "a")]


def one(parent, uid):
    item, = elements(parent, id=uid)
    return item


def figures(page):
    """Cifras principales de las tarjetas, sin confundirlas con el historial."""
    cards = one(parse_html(page), "infraestructura")
    space, cost = elements(cards, "div", **{"class": "resource-figure"})
    return cards, next(elements(space, "strong")).children[0], next(elements(cost, "strong")).children[0]


def check_average(page, *, amount=None, confirmed=True, complete=True):
    section = one(parse_html(page), "cost-average")
    reasons = []
    if not confirmed:
        reasons.append("No hay preguntas confirmadas vigentes en este periodo")
    if not complete:
        reasons.append("Faltan gastos por registrar")
    check.assertEqual([node.children[0] for node in elements(section, "li")], reasons)
    if reasons:
        check.assertIn("Promedio pendiente de cálculo", section)
        check.assertFalse(any(elements(section, "strong")))
    else:
        check.assertIn("Coste por pregunta confirmada", section)
        check.assertEqual(next(elements(section, "strong")).children, [amount])


def instants(node):
    stamps = list(elements(node, "time"))
    check.assertIn("UTC", node)
    for stamp in stamps:
        check.assertRegex(stamp.children[0], r"\d\d:\d\d:\d\d")
        check.assertNotRegex(stamp.children[0], r"\dT\d")
    return [datetime.fromisoformat(dict(stamp.attributes)["datetime"]) for stamp in stamps]


def metric(section, name, number, codes=()):
    item, = elements(section, id="scope-" + name)
    value, = elements(item, "dd")
    check.assertEqual(value.children, [str(number)])
    check.assertTrue(any(elements(item, "dt")))
    rows = list(elements(section, **{"data-scope": name}))
    check.assertEqual(len(rows), int(bool(codes)))
    if codes:
        check.assertEqual([parse_qs(urlsplit(url).query)["pregunta"][0] for url in links(rows[0])], list(codes))


def counts(section, expected):
    stats, = elements(section, "dl", **{"class": "obs-counts"})
    cards = list(elements(stats, "div"))
    check.assertEqual(len(cards), 4)
    for card, number in zip(cards, expected, strict=True):
        label, = elements(card, "dt")
        check.assertTrue(label.children)
        value = next(elements(card, "dd"))
        check.assertEqual(value.children[0].strip(), str(number))
    check_calls(section, expected[-1])


def check_calls(section, number):
    stats, = elements(section, "dl", **{"class": "obs-counts"})
    requests = list(elements(stats, "div"))[-1]
    check.assertEqual(next(elements(requests, "dd")).children, [str(number)])
    anchors = links(requests)
    check.assertEqual(len(anchors), number)
    check.assertEqual(set(anchors), {"#" + dict(p.attributes)["id"]
                                    for p in elements(section, "p", **{"class": "obs-call"}) if "id" in dict(p.attributes)})
    for anchor in anchors:
        check.assertTrue(anchor.startswith("#bloqueo-"))
        one(section, anchor[1:])


def check_selection(doc, section, params, *, pause_path=None):
    if pause_path:
        other = "en" if dict(doc.attributes)["lang"] == "es" else "es"
        selector = notice_form(doc, pause_path, other)
        destination = dict(selector.attributes)["action"]
    else:
        destination = language_destination(doc)
    check.assertEqual(parse_qs(urlsplit(destination).query, keep_blank_values=True),
                      {k: [str(v)] for k, v in params.items()})
    for key, default in (("desde", 0), ("hasta", "")):
        choices = [dict(n.attributes) for n in elements(section, "input", type="radio", name=key)]
        check.assertEqual([c["value"] for c in choices if "checked" in c], [str(params.get(key, default))])
        check.assertTrue(all(c["aria-describedby"].startswith("hito-") for c in choices))
    return destination


def invalid_board(page, locale):
    """El selector sigue disponible, sin resumen, enlaces ni resultados del periodo anterior."""
    doc, section = board(page)
    check.assertIn(("lang", locale), doc.attributes)
    alert, = elements(section, role="alert")
    uid = dict(alert.attributes)["id"]
    one(doc, uid)
    linked = [node for node in elements(doc) if uid in dict(node.attributes).get("aria-describedby", "").split()]
    check.assertEqual(linked, list(elements(section, **{"aria-invalid": "true"})))
    check.assertEqual(len(list(elements(section, autofocus=None))), 1)
    check.assertEqual(len(list(elements(section, **{"aria-invalid": "true"}))), 2)
    for tag in ("dl", "svg", "nav"):
        check.assertFalse(any(elements(section, tag)))
    check.assertFalse(any(elements(section, **{"class": "obs-ref"})))
    for uid in ("momento-publico", "causas-titulo", "availability", "infraestructura",
                "fondo", "participacion", "pauses", "private-help", "cost-periods", "cost-mismatch",
                "cobertura", "evolucion-titulo"):
        check.assertFalse(any(elements(doc, id=uid)))
    home, = elements(doc, **{"class": "obs-links"})
    project = urlsplit(language_destination(doc)).path.removeprefix("/gestion")
    check.assertEqual(links(home), [project, f"/gestion{project}fundadores/"])
    return doc, section


def check_milestone_error(page, params, locale):
    doc, section = invalid_board(page, locale)
    check_selection(doc, section, params)
    picker, = elements(section, "details", open=None)
    form, = elements(picker, "form", method="get", action="#observatorio", **{"class": "obs-milestones"})
    fieldset, = elements(form, "fieldset")
    alert, = elements(fieldset, role="alert", id="error-hitos")
    start, end = params["desde"], params["hasta"]
    check.assertNotIn(f"#{start} → #{end}", section)
    check.assertNotIn(f"#{end} → #{start}", section)
    days = [dict(field.attributes)["value"] for name in ("fecha_desde", "fecha_hasta")
            for field in elements(section, "input", type="date", name=name)]
    check.assertEqual(len(days), 2)
    check.assertLessEqual(date.fromisoformat(days[0]), date.fromisoformat(days[1]))
    if locale == "en":
        check.assertEqual(alert.children, [f"The starting milestone #{start} comes after the ending milestone #{end}. "
                                           "Change either milestone to compare."])
        check.assertIn("Compare milestones", form)
    else:
        check.assertEqual(alert.children, [f"El hito inicial #{start} es posterior al hito final #{end}. "
                                           "Cambia uno de los dos para comparar."])
        check.assertIn("Comparar hitos", form)
    for name in ("desde", "hasta"):
        selected, = elements(fieldset, "input", name=name, checked=None)
        attrs = dict(selected.attributes)
        check.assertEqual(attrs["aria-invalid"], "true")
        check.assertEqual(attrs["aria-describedby"].split(), [f"hito-{params[name]}", "error-hitos"])
        check.assertEqual("autofocus" in attrs, name == "desde")
    if "consumo" in params:
        check.assertTrue(any(elements(form, "input", name="consumo", value=params["consumo"], type="hidden")))
    return doc


def check_day_error(page, params, locale):
    """Dos días válidos invertidos. El aviso queda en el formulario y conserva lo escrito."""
    doc, section = invalid_board(page, locale)
    check.assertEqual(parse_qs(urlsplit(language_destination(doc)).query, keep_blank_values=True),
                      {k: [v] for k, v in params.items()})
    picker, = elements(section, "details", open=None)
    form, = elements(picker, "form", method="get", action="#observatorio", **{"class": "period"})
    alert, = elements(form, role="alert", id="error-fechas")
    start, end = params["fecha_desde"], params["fecha_hasta"]
    if locale == "es":
        check.assertEqual(alert.children, [f"El día inicial {start} es posterior al día final {end}. "
                                           "Cambia uno de los dos para comparar."])
    else:
        check.assertEqual(alert.children, [f"The start date {start} comes after the end date {end}. "
                                           "Change either date to compare."])
    for name in ("fecha_desde", "fecha_hasta"):
        field, = elements(form, "input", type="date", name=name)
        attrs = dict(field.attributes)
        check.assertEqual(attrs["value"], params[name])
        check.assertEqual(attrs["aria-invalid"], "true")
        check.assertEqual(attrs["aria-describedby"].split(), ["error-fechas"])
        check.assertEqual("autofocus" in attrs, name == "fecha_desde")
    if "consumo" in params:
        check.assertTrue(any(elements(form, "input", name="consumo", value=params["consumo"], type="hidden")))
    return doc


def valid_board(page, locale):
    check.assertEqual((page.status_code, page.headers["Content-Language"]), (200, locale))
    doc, section = board(page.content.decode())
    check.assertIn(("lang", locale), doc.attributes)
    check.assertFalse(any(elements(section, role="alert")))
    check.assertFalse(any(elements(section, autofocus=None)))
    check.assertFalse(any(elements(section, "input", **{"aria-invalid": "true"})))
    for node in elements(section, "input"):
        check.assertNotIn("error-", dict(node.attributes).get("aria-describedby", ""))
    check.assertFalse(any(elements(section, "details", open=None)))
    chart, = elements(section, "svg", **{"class": "obs-chart"})
    for series in ("obs-atomic", "obs-confirmed"):
        curve, = elements(chart, "path", **{"class": series})
        check.assertNotRegex(dict(curve.attributes)["d"].lower(), "nan|inf")
    return doc, section


def correct_period(browser, url, doc, form_class, fixes, locale):
    """Enviar los campos del formulario traducido, sin forzar el idioma en la petición."""
    form, = elements(one(doc, "observatorio"), "form", method="get", **{"class": form_class})
    check.assertEqual(dict(form.attributes)["action"], "#observatorio")
    fields = [dict(field.attributes) for field in elements(form, "input")]
    query = {f["name"]: f["value"] for f in fields if f["type"] != "radio" or "checked" in f}
    for name, value in fixes.items():
        check.assertIn(name, query)
        if form_class == "obs-milestones":
            check.assertTrue(any(elements(form, "input", type="radio", name=name, value=str(value))))
        query[name] = str(value)
    fixed, section = valid_board(browser.get(url, query), locale)
    check.assertEqual(parse_qs(urlsplit(language_destination(fixed)).query), {k: [v] for k, v in query.items()})
    return fixed, section, query


def _as_json(events):
    """Mismo valor que recibe el navegador mediante json_script."""
    import json

    return json.loads(json.dumps(events, allow_nan=False))


def check_history_and_present(browser, url, section, locale, usage):
    """Seguir desde la corrección los enlaces de H04 y de vuelta al presente."""
    import json
    from servidor.administracion.actividad import feed

    counts(section, (5, 0, 1, 0))
    switch, = elements(section, "nav", **{"class": "obs-switch"})
    label = "Antes de validar H04" if locale == "es" else "Before validating H04"
    before, = [a for a in elements(switch, "a") if label in a]
    historical = urljoin(url, dict(before.attributes)["href"])
    check.assertEqual(urlsplit(historical).fragment, "observatorio")
    doc, section = valid_board(browser.get(historical), locale)
    destination = check_selection(doc, section, dict(desde=0, hasta=46, consumo=usage))
    counts(section, (5, 0, 2, 1))
    # La historia no sondea: ni región viva, ni instantánea, ni módulo.
    for uid in ("actividad-viva", "actividad-proyecto", "actividad-corte", "actividad-feed",
                "actividad-pregunta", "actividad-accion", "actividad-pendientes"):
        check.assertFalse(any(elements(doc, id=uid)))
    check.assertNotIn("LaHordaActividad", doc)
    check.assertIn("H04", one(section, "bloqueo-H04"))

    # La ficha histórica regresa al corte consultado en esta sesión.
    annual, = elements(one(section, "causa-P17"), "section", **{"data-question": "P23"})
    href, = links(annual)
    check.assertEqual(parse_qs(urlsplit(href).query)["corte"], ["46"])
    question = parse_html(browser.get(href).content.decode())
    check.assertIn(("lang", locale), question.attributes)
    check.assertIn("P23 · v1", one(question, "ficha"))
    back, = elements(question, "a", href=destination + "#observatorio")
    doc, section = valid_board(browser.get(dict(back.attributes)["href"]), locale)
    check.assertEqual(language_destination(doc), destination)
    counts(section, (5, 0, 2, 1))

    present = dict(one(section, "obs-present").attributes)["href"]
    check.assertEqual(present, url + "?consumo=" + usage + "#observatorio")
    response = browser.get(present)
    doc, section = valid_board(response, locale)
    check_selection(doc, section, dict(consumo=usage))
    active, = elements(one(doc, "participacion"), "a", **{"aria-current": "page"})
    check.assertEqual(dict(active.attributes)["href"], f"?consumo={usage}#participacion")
    check.assertIn("#0 → #49", section)
    counts(section, (5, 0, 1, 0))
    check.assertFalse(any(elements(section, id="bloqueo-H04")))
    whole = _check_live_wiring(doc, cut=49)
    # J30. Cada respuesta HTML se compara con feed del mismo corte y rama.
    # Filtrar la actividad global por pregunta no equivale a la rama cuando
    # un corte compartido reúne movimientos de ambas (_check_deferred_lot).
    # Usar el identificador que recibió la vista. No obtener el proyecto
    # esperado de la propia respuesta que estamos comprobando.
    match = response.wsgi_request.resolver_match
    key, = (*match.args, *match.kwargs.values())
    check.assertEqual(json.loads(one(doc, "actividad-proyecto").children[0]), str(key))
    check.assertEqual(whole, _as_json(feed(key, 49)))
    scoped = {}
    for code in ("P30", "P31"):
        link, = elements(one(doc, "actividad-viva"), "a", **{"data-question": code})
        href = dict(link.attributes)["href"]
        check.assertEqual(parse_qs(urlsplit(href).query), {"consumo": [usage], "pregunta": [code]})
        page, _ = valid_board(browser.get(href), locale)
        # _check_live_wiring conserva el aislamiento independiente de la rama.
        scoped[code] = _check_live_wiring(page, cut=49, branch=code)
        check.assertEqual(scoped[code], _as_json(feed(key, 49, code)))
        # H04 ya está autorizada. El descuento de P30 sigue pendiente para P31.
        check.assertEqual(json.loads(one(page, "actividad-pendientes").children[0]),
                          ["P30"] if code == "P31" else [])
    _check_branch_orders(key, whole, scoped["P30"], scoped["P31"])
