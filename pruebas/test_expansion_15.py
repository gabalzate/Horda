"""La Horda · F09. Ayuda por rama, acuses por versión y relevo con datos ficticios."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import time
import unittest


class Expansion(unittest.TestCase):
    def ensayo(self, caso):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "pruebas.test_expansion_15", directory, caso],
                cwd=Path(__file__).resolve().parent.parent,
                env=dict(PATH=os.defpath, HOME=directory, TMPDIR=directory, PYTHONUTF8="1",
                         LA_HORDA_SOLO_FICTICIOS="1"),
                capture_output=True, text=True, timeout=240)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("F09 completado " + caso, result.stdout)

    def test_ayuda_cierra_la_plaza_de_la_hija_y_releva_la_hoja_hermana(self):
        self.ensayo("ayuda")

    def test_ayuda_abreviada_o_contradictoria_respeta_la_version(self):
        self.ensayo("version")

    def test_acuse_de_division_con_otras_hijas_bloquea_el_recorrido(self):
        self.ensayo("acuse")


def _version(c, project, child, sibling, step, calls):
    """Solo una solicitud coherente con la versión detiene la rama, nunca a la hermana."""
    from servidor.agentes import ejecucion, mercado
    from servidor.investigacion.acciones import append, editing, timeline
    from servidor.investigacion.grafo import snapshot

    pid, event = project.pk, child["event_id"]
    step("proposed")
    scope = ejecucion.alcance_real(project, snapshot(pid), event, user=c.owner)
    sister = ejecucion.alcance_real(project, snapshot(pid), sibling["event_id"], user=c.owner)
    task = timeline(pid, event_id=event).get(kind="market.publish", data__role="round_proposal").data
    actor = scope["identities"]["Nara"]
    reference = dict(execution_id=scope["execution_id"], permission_sequence=scope["permission_sequence"])
    contradictions = (dict(question_id=sister["question_id"]), dict(target_version="V999"),
                      dict(target_version=None), dict(execution_id="otra-ejecucion"),
                      dict(permission_sequence=scope["permission_sequence"] + 1))
    with editing(pid) as locked:
        for change in contradictions:
            append(locked, event, kind="real.human_help", actor_id=actor,
                   reason="Referencia contradictoria ficticia", data=dict(reference, **change))
    graph = snapshot(pid)
    c.assertTrue(mercado._planning_open(graph, task))
    # La hija completa su apertura. Ninguna referencia ajena la detiene.
    step("proposed")
    rows = timeline(pid, event_id=event)
    c.assertEqual(calls[4:], [graph.nodes[child["question_id"]]["text"]] * 2)
    c.assertEqual(rows.filter(kind="round.initial").count(), 2)
    # La solicitud abreviada anterior a target_version sigue identificada por el evento.
    with editing(pid) as locked:
        append(locked, event, kind="real.human_help", actor_id=actor, reason="Ayuda ficticia abreviada",
               data=dict(reference, phase="proponer"))
    graph = snapshot(pid)
    c.assertFalse(mercado._planning_open(graph, task))
    step("proposed")
    c.assertEqual(calls[-1], graph.nodes[sibling["question_id"]]["text"])
    c.assertFalse(rows.filter(kind="round.reveal").exists())
    history = timeline(pid, until=graph.cut)
    c.assertTrue(ejecucion.ayuda_pendiente_real(history, scope))
    c.assertFalse(ejecucion.ayuda_pendiente_real(history, sister))
    c.assertFalse(ejecucion.ayuda_pendiente_real(history, dict(scope, execution_id="ejecucion-sin-ayuda")))


def _acuse(c, project, step):
    """La división y su acuse deben citar las mismas versiones de las hijas."""
    from unittest.mock import patch
    from servidor.investigacion import acciones, motor

    write = acciones.append

    def registrar(*args, **kwargs):
        data = kwargs.get("data")
        if kwargs.get("kind") == "planning.action" and data.get("phase") == "decidir":
            result = data["result"]
            first, second = result["children"]
            kwargs["data"] = dict(data, result=dict(result, children=[first, dict(second, event_id="otro")]))
        return write(*args, **kwargs)

    with patch.object(acciones, "append", registrar):
        step("split")
    rows = acciones.timeline(project.pk, event_id=project.root_id)
    split, ack = rows.get(kind="tree.decision"), rows.get(kind="planning.action", data__phase="decidir")
    step("blocked")
    c.assertFalse(acciones.timeline(project.pk).filter(sequence__gt=ack.sequence, kind="round.initial").exists())
    with c.assertRaises(PermissionError):
        motor.comprobar_acuse_decision(split, ack.data["result"], cut=ack.data["cut"])
    # El acuse breve fijado al corte de la fila puede omitir las hijas, nunca contradecirlas.
    brief = dict(sequence=split.sequence, kind=split.kind, decision="split")
    motor.comprobar_acuse_decision(split, brief, cut=split.sequence)
    for result, cut in ((ack.data["result"], split.sequence), (brief, ack.data["cut"])):
        with c.assertRaises(PermissionError):
            motor.comprobar_acuse_decision(split, result, cut=cut)


def _recorrido(root, caso):
    from pruebas.test_portal_investigacion import Casos, _configurar
    _configurar(root)

    from django.db import transaction
    from kit.nucleo import instalar
    from pruebas.test_recorrido_13c import QUESTION, USAGE, respuesta
    from servidor.administracion import estado
    from servidor.administracion.models import Project
    from servidor.agentes import catalogo, conexion_real, fundadores, mercado, presupuesto_real
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.estructura import open_leaves
    from servidor.investigacion.grafo import snapshot

    class Portal(Casos, unittest.TestCase):
        pass

    c = Portal()
    c.setUpClass()
    c.setUp()
    fields = c.form(c.html(c.client.get(c.url("new_project"))), "new_project")
    fields["question"] = QUESTION
    c.assertEqual(c.client.post(c.url("new_project"), fields).status_code, 302)
    project = Project.objects.select_related("root").get(root__text=QUESTION)
    pid = project.pk
    directory = instalar.private(root / "perfiles")
    ids = conexion_real._identificar(directory, {}, crear=True)
    ids.update({key: sha256(key.encode()).hexdigest() for key in catalogo.FOUNDERS - ids.keys()})
    profiles = presupuesto_real.perfiles()
    now = int(time())
    rates = {m: dict(version="ficticia", input=1, cache=1, output=1) for m in profiles.values()}
    catalogo.PROVIDER_RATES = {(m, "ficticia"): dict(provider="doble", rate=r, start=now - 100, end=now + 3600)
                               for m, r in rates.items()}
    fundadores.connect(user=c.owner, project_id=pid, identities=ids, daily_tokens=1000000,
                       individual={ids[n]: 500000 for n in profiles}, period_start=now - 100,
                       period_end=now + 3600, included_micros=140 * fundadores.MICRO,
                       included_only=True, rates=rates, reason="Cuenta ficticia de expansión")
    calls = []

    def transport(request):
        c.assertFalse(transaction.get_connection().in_atomic_block)
        context = json.loads(request["messages"][1]["content"])
        calls.append(context["question"])
        data = respuesta(context, request["model"])
        return dict(model=request["model"], content=json.dumps(data), usage=USAGE.copy())

    transport.ficticio = transport.local_only = True

    def worker():
        return conexion_real.conectado(directory, user=c.owner, transporte=transport,
                                       servicios=conexion_real._servicios(pid, c.owner))

    def change(action):
        view = estado.preview(pid, user=c.owner, action=action)
        estado.apply_change(pid, user=c.owner, action=action, reason="Intervención ficticia",
                            expected_sequence=view["sequence"], expected_fingerprint=view["fingerprint"])

    def step(expected):
        result = w.paso()
        c.assertEqual(result["state"], expected, (result, calls))

    with worker() as w:
        step("waiting")
        fields = c.form(c.manage(project), "connect_real", project)
        fields.update(real_daily_tokens="1000000", real_limit_Atlas="500000", real_limit_Nara="500000")
        c.assertEqual(c.client.post(c.url("connect_real", project), fields).status_code, 302)
        fields = c.form(c.manage(project), "prepare_real", project)
        fields.update(real_minutes="10", real_tokens="30000", real_margin="100", real_children="1")
        confirmation = c.form(c.html(c.client.post(c.url("prepare_real", project), fields)), "start_real", project)
        c.assertEqual(c.client.post(c.url("start_real", project), confirmation).status_code, 302)
        grant = timeline(pid).get(kind="real.permit")
        c.assertFalse(calls)
        for state in ("proposed", "proposed", "revealed", "discussed"):
            step(state)
        if caso == "acuse":
            _acuse(c, project, step)
            c.assertEqual(len(calls), 4)
            return
        step("split")
        split = timeline(pid, event_id=project.root_id).get(kind="tree.decision")
        first, second = split.data["children"]
        ack = timeline(pid, event_id=project.root_id).get(kind="planning.action", data__phase="decidir")
        c.assertEqual(ack.data["result"]["children"],
                      [dict(question_id=h["question_id"], event_id=h["event_id"]) for h in (first, second)])
        change("pause")
        step("waiting")
        c.assertFalse(timeline(pid).filter(kind="market.publish", sequence__gt=split.sequence).exists())
        change("resume")

    with worker() as w:
        if caso == "version":
            _version(c, project, first, second, step, calls)
            return
        # Doble del intérprete. El libro, la autorización y el árbol son los del proyecto.
        from unittest.mock import patch
        from servidor.investigacion import deliberacion

        with patch.object(deliberacion, "interpretar", return_value=dict(human_help="Falta la agenda ficticia")):
            step("waiting")
        help_row = timeline(pid).get(kind="real.human_help")
        c.assertEqual(help_row.event_id, first["event_id"])
        c.assertEqual((help_row.data["execution_id"], help_row.data["permission_sequence"]),
                      (grant.pk.hex, grant.sequence))
        c.assertEqual(help_row.data["target_version"], f"V{snapshot(pid).nodes[first['question_id']]['version']}")
        task = timeline(pid, event_id=first["event_id"]).get(kind="market.publish", data__role="round_proposal")
        c.assertFalse(mercado._planning_open(snapshot(pid), task.data))
        for state in ("proposed", "proposed", "revealed", "discussed", "atomic", "published", "waiting"):
            step(state)
        c.assertEqual(timeline(pid).filter(kind="real.human_help").count(), 1)
        graph = snapshot(pid)
        leaf = graph.nodes[second["question_id"]]
        c.assertEqual(calls[5:], [leaf["text"]] * 4)
        # El acuerdo de atomicidad deja la hoja abierta para comprobarla.
        c.assertIn(second["question_id"], open_leaves(graph))
        offer = timeline(pid).get(kind="market.publish", data__role="check")
        c.assertEqual((offer.event_id, offer.data["target_version"]), (second["event_id"], f"V{leaf['version']}"))
        session = mercado.Session("relevo-ficticio", "sesion-ficticia", frozenset({offer.data["skill"]}),
                                  10, 30000, delegated=True)
        task = mercado.select_split_leaf(pid, split.pk, session=session)
        c.assertEqual({k: task[k] for k in ("event_id", "question_id", "target_version", "role", "task_id")},
                      dict(event_id=second["event_id"], question_id=second["question_id"],
                           target_version=offer.data["target_version"], role="check", task_id=offer.data["task_id"]))
        booking = dict(session=session, task_id=task["task_id"], task_version=task["task_version"],
                       role=task["role"], slot_id=task["slot_ids"][0])
        lease = mercado.reserve_task(pid, **booking)
        c.assertEqual(mercado.reserve_task(pid, **booking), lease)
        c.assertFalse(mercado.open_task_ids(pid, second["event_id"], now=None))
        c.assertEqual(len(calls), 9)


if __name__ == "__main__":
    if os.environ.get("LA_HORDA_SOLO_FICTICIOS") != "1":
        raise SystemExit("Solo se admite la ejecución aislada con datos ficticios.")

    def local(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.bind", "socket.sendto", "socket.sendmsg"}:
            raise RuntimeError("Red deshabilitada durante el recorrido")

    sys.addaudithook(local)
    with tempfile.TemporaryDirectory(dir=sys.argv[1]) as path:
        _recorrido(Path(path), sys.argv[2])
    print("F09 completado " + sys.argv[2])
