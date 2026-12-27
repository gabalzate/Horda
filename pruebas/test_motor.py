"""Selección de un paso con originales de O07 y permisos locales ficticios."""

from contextlib import contextmanager
from copy import deepcopy
from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
import unittest
from uuid import uuid4

from pruebas.test_propuestas import current, previous
from servidor.investigacion.motor import advance, apply_step, read_round


def assessment():
    return dict(selected=2, scope="Sede norte", reason="Una medición basta", dissent=["Falta la tarde"],
                closure_criteria=["Tarifa y fecha"], assessment=dict(bounded=True, independent_check=True,
                little_gain=True), assessment_reasons=dict(bounded="Una hora y una sede",
                independent_check="Otra persona coteja la tarifa", little_gain="Se duplicaría la consulta"))


def reading():
    return dict(state=dict(project_id="local", event_id="p1", target_version="V1", status="debate",
                           execution_id="permiso", origin=dict(kind="administrator", depth=0),
                           inference_authorized=False, pending_runs=0, proposals=2, cut=7),
                verified=True, debate=dict(opening=dict(sequence=5), proposals=[
                    dict(actor="Atlas", sequence=2, proposal=previous()),
                    dict(actor="Nara", sequence=4, proposal=current())],
                    comments=[dict(sequence=6, actor="Iris", target=2, action="ampliar",
                                   reason="Comparar ambas franjas", evidence="Tarifario local")]))


def step(data, **changes):
    args = dict(target_version="V1", request_id="r1", cut=7, decision=assessment())
    return advance("local", "p1", reading=data, **(args | changes))


class MotorTests(unittest.TestCase):
    def waiting(self, result):
        self.assertEqual(result.step, "wait")
        self.assertTrue(result.reason)
        self.assertEqual(result.receipt(), {})

    def test_scope_and_waits(self):
        self.waiting(step({}))
        for key, val in (("project_id", "otro"), ("event_id", "p2"), ("target_version", "V2"),
                         ("execution_id", None), ("origin", None), ("inference_authorized", True),
                         ("pending_runs", 1), ("status", "paused"), ("status", "token_limit"),
                         ("status", "waiting_inputs"), ("status", "atomic"), ("status", "split")):
            with self.subTest(key=key, val=val):
                data = reading()
                data["state"][key] = val
                self.waiting(step(data))
        self.waiting(step(dict(reading(), verified=False)))
        self.waiting(step(reading(), cut=6))
        self.waiting(step(reading(), request_id=""))

    def test_two_accredited_originals_before_criticism(self):
        data = reading()
        debate = data["debate"]
        first, second = debate["proposals"]
        debate.update(proposals=[], comments=[{}])
        self.waiting(step(data, decision=None))
        for invalid in ([], [first], [first, dict(second, actor="Atlas")],
                        [first, dict(second, sequence=2)], [first, dict(second, sequence=5)],
                        [first, dict(second, proposal=current(activities=[]))],
                        [first, dict(second, proposal={"titulo": "sin objetivos"})]):
            debate.update(proposals=invalid, comments=[])
            self.waiting(step(data, decision=None))
        debate.update(proposals=[first, second], comments=[{}])
        self.waiting(step(data))
        debate["comments"] = []
        self.assertEqual(step(data, decision=None).step, "discuss")
        self.waiting(step(data))

    def test_criticism_requires_target_reason_and_evidence(self):
        for key, value in (("target", 3), ("reason", " "), ("actor", ""), ("evidence", None),
                           ("sequence", 5), ("sequence", 8), ("action", "confirmar")):
            data = reading()
            data["debate"]["comments"][0][key] = value
            self.waiting(step(data))

    def test_activity_must_reference_its_own_proposal(self):
        data = reading()
        first, second = data["debate"]["proposals"]
        first["proposal"]["specific_objectives"].extend(["Cotejar horarios", "Comparar sedes"])
        activity = second["proposal"]["activities"][0]
        activity["objective_index"] = 3  # Solo existe en el otro original.
        result = step(data)
        self.waiting(result)
        self.assertIn("objetivo específico", result.reason)
        activity["objective_index"] = 0
        self.assertEqual(step(data).step, "atomic")

    def test_atomicity_requires_exact_checks_and_reasons(self):
        for field in ("assessment", "assessment_reasons"):
            for key in ("bounded", "independent_check", "little_gain"):
                with self.subTest(field=field, key=key):
                    item = assessment()
                    value = item[field].pop(key)
                    self.waiting(step(reading(), decision=item))
                    item[field][key] = value
                    item[field]["extra"] = value
                    self.waiting(step(reading(), decision=item))

    def test_dissent_and_criteria_are_independent_of_criticism(self):
        data = reading()
        snapshot = deepcopy(data)
        self.assertEqual(step(data, decision=None).step, "decide")
        result = step(data)
        self.assertEqual((result.step, result.dissent), ("atomic", ("Falta la tarde",)))
        self.assertEqual(data, snapshot)
        for key in ("bounded", "independent_check", "little_gain"):
            item = assessment()
            item["assessment"][key] = False
            self.assertEqual(step(data, decision=item).step, "reconsider")
            item["assessment_reasons"][key] = ""
            self.waiting(step(data, decision=item))
        for key in ("reason", "selected", "scope", "closure_criteria", "assessment_reasons", "dissent"):
            item = assessment()
            del item[key]
            self.waiting(step(data, decision=item))

    def test_branches_are_not_activities(self):
        data = reading()
        item = assessment()
        del item["assessment"], item["assessment_reasons"]
        item.update(selected=4, children=[dict(branch_index=i, closure_criteria=["Tarifa vigente"],
                    scope="Sede local", general_objective="Comparar las tarifas",
                    specific_objectives=["Anotar la hora"], assumptions=[]) for i in range(2)])
        self.waiting(step(data, decision=item))
        data["debate"]["proposals"][1]["proposal"]["branches"] = [
            dict(text=f"¿Cuánto cuesta la sala {i}?", contribution=f"Tarifa {i}") for i in range(2)]
        self.assertEqual(step(data, decision=item).step, "split")
        for changes in (dict(branch_index=0), dict(branch_index=True), dict(branch_index=-1),
                        dict(text="Otra"), dict(contribution="Otro"), dict(closure_criteria=[]), dict(scope="")):
            invalid = deepcopy(item)
            invalid["children"][1].update(changes)
            self.waiting(step(data, decision=invalid))

    def test_disagreement_remains_open(self):
        data = reading()
        note, = data["debate"]["comments"]
        note["action"] = "refutar"
        silent = dict(assessment(), dissent=[])
        self.waiting(step(data, decision=silent))
        for state in ("pendiente", "en_evaluacion", "respondida", "resuelta", "descartada"):
            note.update(objection_status=dict(state=state))
            expected = "atomic" if state in ("resuelta", "descartada") else "wait"
            self.assertEqual(step(data, decision=silent).step, expected)

    def test_two_refutations_on_distinct_targets(self):
        for pending in (6, 7, None):
            with self.subTest(pendiente=pending):
                data = reading()
                debate = data["debate"]
                first, second = (item["sequence"] for item in debate["proposals"])
                base, = debate["comments"]
                debate["comments"] = [
                    dict(base, sequence=6, target=first, action="refutar"),
                    dict(base, sequence=7, target=second, action="refutar", actor="Atlas",
                         reason="La tarifa no indica la franja", evidence="Cartel de la sede")]
                for note in debate["comments"]:
                    state = "pendiente" if note["sequence"] == pending else "resuelta"
                    note["objection_status"] = dict(state=state)

                snapshot = deepcopy(data)
                silent = step(data, decision=dict(assessment(), dissent=[]))
                if pending is None:
                    self.assertEqual((silent.step, silent.dissent), ("atomic", ()))
                else:
                    self.waiting(silent)
                    self.assertIn("disenso", silent.reason)
                self.assertEqual(data, snapshot)
                result = step(data)
                self.assertEqual((result.step, result.dissent), ("atomic", ("Falta la tarde",)))
                self.assertEqual(data, snapshot)

    def test_retry_returns_original_cut_without_reapplying(self):
        data = reading()
        initial = step(data)
        self.assertEqual(step(deepcopy(data)), initial)
        saved = initial.receipt()
        data["state"].update(cut=9, status="atomic")
        replay = step(data, receipts=saved)
        self.assertEqual((replay.step, replay.previous, replay.cut), ("retry", initial.step, 7))
        self.assertEqual(replay.receipt(), {})
        self.waiting(step(data, receipts=saved, target_version="V2"))
        changed = deepcopy(data)
        changed["state"]["target_version"] = "V2"
        self.waiting(step(changed, receipts=saved, target_version="V2"))
        self.waiting(step(data, receipts=saved, cut=9))
        self.waiting(step(data, receipts=saved, decision=dict(assessment(), dissent=[])))
        data["state"]["execution_id"] = "otro"
        self.waiting(step(data, receipts=saved))

    @unittest.skipUnless(find_spec("django"), "Falta Django")
    def test_portal_and_kit(self):
        with TemporaryDirectory(prefix="motor-") as root:
            env = dict(TMPDIR=root, PATH=os.defpath, LA_HORDA_SOLO_FICTICIOS="1",
                       LA_HORDA_BASE_RESERVADA=f"sqlite:{root}/history.db")
            result = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "pruebas.test_motor", root],
                                    cwd=Path(__file__).resolve().parents[1], env=env,
                                    text=True, capture_output=True, timeout=50)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("J33 y J34 · P1 a P4 · 4 etapas · 1 avance · 1 entrega · 73 tokens ficticios", result.stdout)
        self.assertIn("OK motor", result.stdout)


@contextmanager
def published_leaf(root):
    """Publicar P4 sin entregas y dejar que cada escenario controle el relevo."""
    from datetime import UTC, datetime
    from django.db import connection, transaction
    from django.test.html import parse_html
    from django.urls import reverse
    from pruebas.idioma_case import elements
    from pruebas.paginacion_case import one
    from pruebas.relevo_hoja_case import _same_trial
    from pruebas.test_ejecucion import connections
    from kit import planificar
    from pruebas.portal_case import activation_id, administrator, check, client, submit
    from servidor import portal
    from servidor.administracion.models import Project
    from servidor.agentes import ejecucion, fundadores, planificacion
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderEvent
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.grafo import depend, snapshot
    from servidor.telemetria.models import QuestionEvent

    browser, admin = administrator()
    form = dict(activation_id=activation_id(browser.get("/nueva/")), question="¿Cuánto cuestan las salas de la sede norte?",
                cfg_initial_depth="2")
    path = submit(browser, "/nueva/", form).url
    project = Project.objects.get()
    pid, eid = project.pk, project.root_id
    rows = timeline(pid)

    def post(action, data, expected=200):
        response = browser.post("/gestion" + path, dict(action=action, data=data),
                                content_type="application/json", HTTP_X_CSRFTOKEN=browser.cookies[portal.CSRF_COOKIE_NAME].value)
        check.assertEqual(response.status_code, expected, response.content[:180])
        return response.json()

    def select(expected, **changes):
        before = rows.count(), FounderEvent.objects.count()
        view = read_round(pid, eid, user=admin)
        args = dict(cut=view["state"]["cut"], request_id=uuid4().hex, target_version="V1")
        result = advance(pid, eid, reading=view, **(args | changes))
        check.assertEqual(result.step, expected, result)
        check.assertEqual(before, (rows.count(), FounderEvent.objects.count()))
        return result

    def apply(action, result, fields, expected=200):
        return post(action, dict(event_id=eid, request_id=result.request_id, cut=result.cut, input=fields), expected)

    select("wait")
    profiles = root / "perfiles"
    profiles.mkdir(mode=0o700)
    identities = {}
    for name in fundadores.PROFILES:
        directory = profiles / name.lower()
        directory.mkdir(mode=0o700)
        installed = planificar.distribution(directory)
        identities[name] = installed.open_profile(directory / "kit", name.lower()).agent_id
    now = int(time())
    post("connect_founders", dict(identities=identities, daily_tokens=900, period_start=now-30, period_end=now+86400))

    def start(allow):
        return post("start", dict(event_id=eid, target_version="V1", estimated_minutes=6,
                                  estimated_tokens=90, margin=10, allow_children=allow))

    # J33. El único inicio procede del formulario real de P1 con perfiles conectados.
    links = connections(root, identities, admin, lambda: datetime.fromtimestamp(int(time()), UTC).isoformat())
    check.assertTrue(fundadores.record_connections(links, user=admin))
    home = path + "?pregunta=P1"
    screen = parse_html(browser.get(home).content.decode())
    control = one(screen, "form", id="inicio-investigacion")
    action = reverse("start_research", args=[pid])
    check.assertEqual(dict(control.attributes)["action"], action)
    inputs = {k: dict(one(control, "input", name=k).attributes)["value"] for k in ("event_id", "target_version")}
    check.assertEqual(inputs, dict(event_id=eid, target_version="V1"))
    started = submit(browser, action, dict(inputs, estimated_minutes=6, estimated_tokens=90,
                                           margin=10, allow_children=1))
    check.assertEqual((started.status_code, started.url), (302, path + "?vista=red&pregunta=P1"))
    initial = start(True)  # La API administrativa recupera el mismo permiso.
    check.assertEqual(rows.get(kind="execution.start").pk.hex, initial["execution_id"])

    def progress(*expected):
        response = browser.get(started.url)
        check.assertEqual(response.status_code, 200)
        panel = one(parse_html(response.content.decode()), "ol", id="inicio-sondeo")
        fields = dict(panel.attributes)
        check.assertEqual((fields["data-project"], fields["data-execution"]), (pid, initial["execution_id"]))
        check.assertEqual(fields["data-complete"], "1" if len(expected) == 4 else "0")
        stages = [dict(item.attributes) for item in elements(panel, "li")]
        check.assertEqual([item["data-stage"] for item in stages], ["start", "activity", "critique", "offer"])
        check.assertEqual([item["data-stage"] for item in stages if item["data-reached"] == "1"], list(expected))
        return panel

    progress("start")
    branches = [dict(text=f"¿Cuánto cuesta la sala {name}?", contribution=f"Tarifa de {name}")
                for name in ("Azul", "Verde")]

    def discuss(first, second, action="ampliar"):
        acks = []
        for author, proposal in (("Atlas", first), ("Nara", second)):
            select("kit_proposals")
            payload = dict(project_id=pid, event_id=eid, agent=author.lower(), identity=identities[author],
                           alias=author, minutes=60, transport="rest", request_id=uuid4().hex, proposal=proposal)
            acks.append(planificar.execute(profiles / author.lower(), "proponer", payload, review=lambda _: True))
            check.assertEqual(read_round(pid, eid, user=admin)["debate"]["proposals"], [])
        records = rows.filter(event_id=eid)
        check.assertTrue(planificacion.receipts_match(records))
        check.assertCountEqual(records.filter(kind="round.initial").values_list("actor_id", flat=True),
                               [identities["Atlas"], identities["Nara"]])
        if eid == project.root_id and pid == initial["project_id"]:
            progress("start", "activity")
        reveal = select("reveal")
        apply("reveal", reveal, dict(reason="Comparar las tarifas por hora"))
        selected = acks[0]["sequence"]
        apply("discuss", select("discuss"), dict(target=selected, action=action,
              comment="Verificar la franja horaria", evidence="Tarifario local"))
        select("decide")
        print("Ronda", eid, [a["sequence"] for a in acks], reveal.cut)
        return selected

    def leaves():
        filters = dict(project_id=pid, skill="tarifas", minutes=60, tokens=200)
        return planificar.execute(profiles / "atlas", "hojas", filters, review=check.fail)["leaves"]

    def confirm(fields, kind, *, local=False):
        result = select(kind, decision=fields)
        args = dict(user=admin, request_id=result.request_id, cut=result.cut, decision=fields)
        ack = apply_step(pid, eid, target_version="V1", **args) if local else apply("decide", result, fields)
        check.assertEqual((ack["request_id"], ack["decision"]), (result.request_id, kind))
        check.assertEqual(rows.get(kind="tree.decision", event_id=eid).sequence, ack["sequence"])
        stored = rows.get(kind="planning.action", event_id=eid, data__request_id=result.request_id)
        check.assertEqual((stored.data["cut"], stored.data["result"]), (result.cut, ack))
        check.assertLess(result.cut, ack["sequence"])
        check.assertLess(ack["sequence"], stored.sequence)
        prior = list(rows.values()), FounderEvent.objects.count(), QuestionEvent.objects.count()
        connection.close()
        check.assertEqual(ack, apply("decide", result, fields))
        check.assertEqual(ack, apply_step(pid, eid, target_version="V1", **args))
        with check.assertRaisesRegex(Rejected, "authorization_required"):
            apply_step(pid, eid, target_version="V2", **args)
        conflict = apply("decide", result, dict(fields, reason="Otro motivo"), 409)
        check.assertEqual(conflict["error"]["code"], "request_conflict")
        check.assertEqual(prior, (list(rows.values()), FounderEvent.objects.count(), QuestionEvent.objects.count()))
        return result, ack

    selected = discuss(dict(previous(), branches=branches), current(), "refutar")
    progress("start", "activity", "critique")
    parts = [dict(branch_index=i, scope="Sede norte", general_objective=b["contribution"],
                  specific_objectives=["Cotejar precios por hora"], assumptions=[],
                  closure_criteria=["Comparar tarifas del mismo año"]) for i, b in enumerate(branches)]
    split = dict(selected=selected, reason="Cada sala publica su propia tarifa", scope="Sede norte",
                 dissent=[], closure_criteria=["Cotejar las dos salas"], children=parts)
    refused = apply("decide", select("wait", decision=split), split, 409)
    check.assertIn("disenso", refused["error"]["reason"])
    check.assertFalse(rows.filter(kind="tree.decision").exists())
    split["dissent"] = ["Falta comparar la franja de tarde"]
    _, division = confirm(split, "split")
    debate = read_round(pid, eid, user=admin)["debate"]
    check.assertEqual(debate["comments"][0]["objection_status"]["state"], "pendiente")
    check.assertEqual(debate["decision"]["dissent"], split["dissent"])
    public = post("status", dict(event_id=eid))["debate"]["decision"]
    check.assertIn(split["dissent"][0], client().get(public["url"]).content.decode())
    check.assertEqual(division["pending"], [])
    check.assertEqual(leaves(), [])
    eid, shared = (child["event_id"] for child in division["children"])
    select("kit_proposals")
    grant = ejecucion.delegate(pid, eid, parent_event_id=project.root_id)
    check.assertEqual(grant["origin"]["sequence"], division["sequence"])
    check.assertEqual(grant["origin"]["execution_id"], initial["execution_id"])
    # Atlas propone cotejar con Verde y medir el precio matinal en Azul.
    morning = dict(text="¿Cuánto cuesta la mañana en Azul?", contribution="Tarifa matinal")
    selected = discuss(dict(previous(), branches=[morning, branches[1]]),
                       current(general_objective="Medir el coste por hora de la sala Azul"))
    inner = dict(split, selected=selected, reason="Cotejar la mañana con Verde", dissent=[],
                 children=[dict(parts[0], general_objective=morning["contribution"]), parts[1]])
    before = snapshot(pid)
    with transaction.atomic():
        depend(pid, consumer="P2", prerequisite="P3", actor_id="equipo", reason="Falta la tarifa de Verde")
        wait = select("wait", decision=inner)
        check.assertIn("Faltan datos", apply("decide", wait, inner, 409)["error"]["reason"])
        transaction.set_rollback(True)
    # La primera hija se llegaría a escribir antes de detectar el ciclo P2 -> P2.
    same = dict(parts[0], **branches[0])
    del same["branch_index"]
    cycle = dict(inner, children=[inner["children"][0], same])
    apply("decide", select("split", decision=cycle), cycle, 400)
    check.assertEqual(snapshot(pid), before)
    check.assertEqual(QuestionEvent.objects.filter(project_id=pid).count(), 3)
    _, nested = confirm(inner, "split", local=True)
    new, reused = nested["grants"]
    check.assertFalse(new["reused"])
    check.assertTrue(reused["reused"])
    check.assertEqual(reused, dict(division["grants"][1], reused=True))
    check.assertEqual((new["origin"]["depth"], new["origin"]["execution_id"],
                       new["origin"]["sequence"]), (2, grant["execution_id"], nested["sequence"]))
    check.assertEqual(snapshot(pid, until=nested["sequence"] - 1).nodes, before.nodes)
    graph = snapshot(pid)
    check.assertEqual(graph.children["P2"], ["P4", "P3"])
    check.assertEqual(graph.children["P1"], ["P2", "P3"])
    check.assertEqual(QuestionEvent.objects.filter(project_id=pid).count(), 4)
    for kind in ("round.start", "execution.start", "market.publish"):
        check.assertEqual(rows.filter(event_id=shared, kind=kind).count(), 1)
    eid = new["event_id"]
    slots = [dict(text=f"¿Qué cuesta la hora {n}?", contribution=f"Hora {n}") for n in (8, 9)]
    selected = discuss(dict(previous(), branches=slots), current(general_objective="Contrastar la mañana"))
    with transaction.atomic():
        deeper = dict(inner, selected=selected, reason="Dos horas de la mañana",
                      children=[dict(part, general_objective=slots[i]["contribution"])
                                for i, part in enumerate(parts)])
        limited = apply("decide", select("split", decision=deeper), deeper)
        check.assertEqual([p["reason"] for p in limited["pending"]], ["depth_limit"] * 2)
        check.assertEqual(limited["grants"], [])
        states = {r["event_id"]: r.get("status") for r in post("status", {})["rounds"]}
        for branch in limited["children"]:
            check.assertEqual(states[branch["event_id"]], "depth_limit")
        transaction.set_rollback(True)
    fields = dict(assessment(), selected=selected)
    result, saved = confirm(fields, "atomic")
    check.assertEqual(select("retry", cut=result.cut, request_id=result.request_id,
                             receipts=result.receipt(), decision=fields).cut, result.cut)
    public = post("status", dict(event_id=eid))["debate"]["decision"]
    page = client().get(public["url"]).content.decode()
    for text in ("Verificar la franja horaria", fields["reason"], fields["dissent"][0]):
        check.assertIn(text, page)
    check.assertEqual(rows.filter(kind="tree.decision", event_id=eid).count(), 1)
    check.assertEqual(leaves(), [])
    work = dict(cut=rows.last().sequence, work={eid: dict(skill="tarifas", estimated_minutes=8, estimated_tokens=120)})
    published = post("publish_leaves", work)
    check.assertEqual(post("publish_leaves", work), published)
    leaf, = leaves()
    check.assertEqual((leaf["event_id"], leaf["task_id"]), (eid, published["tasks"]["P4"]))
    # J34. Ceder la misma hoja visible en el panel a una instalación ajena.
    panel = progress("start", "activity", "critique", "offer")
    offer = one(panel, "li", **{"data-stage": "offer"})
    check.assertIn(leaf["task_id"], offer)
    one(offer, "a", href=path + "?pregunta=P4#ficha")
    check.assertNotIn('id="inicio-sondeo"', client().get(started.url).content.decode())
    with _same_trial():
        yield leaf, profiles / "atlas", identities["Atlas"], leaves
    check.assertEqual(progress("start", "activity", "critique", "offer").children, panel.children)
    print("OK motor", pid, division["sequence"], nested["sequence"], result.cut, saved["sequence"], leaf["task_id"])

    path = submit(browser, "/nueva/", dict(form, activation_id=activation_id(browser.get("/nueva/")))).url
    project = Project.objects.exclude(pk=pid).get()
    pid, eid = project.pk, project.root_id
    rows = timeline(pid)
    start(False)
    selected = discuss(dict(previous(), branches=branches), current())
    _, denied = confirm(dict(split, selected=selected), "split")
    check.assertEqual(denied["grants"], [])
    check.assertEqual([p["reason"] for p in denied["pending"]], ["authorization_required"] * 2)
    check.assertEqual(rows.filter(kind="execution.start").count(), 1)
    check.assertEqual(rows.filter(kind="market.publish").count(), 1)


def exercise(root):
    from pruebas.portal_case import check
    from pruebas.relevo_hoja_case import _prepare_founder, exercise_founder

    with published_leaf(root) as (leaf, directory, founder_id, _):
        request = _prepare_founder(directory, leaf, founder_id)
        handoff = exercise_founder(root, leaf, founder_id, request_id=request)
        check.assertEqual((handoff["usage_reports"], handoff["measured"]), (1, 73))
    print("J33 y J34 · P1 a P4 · 4 etapas · 1 avance · 1 entrega · 73 tokens ficticios")


if __name__ == "__main__":
    from pruebas.portal_case import setup

    directory = Path(sys.argv[1])
    setup(directory)
    exercise(directory)
