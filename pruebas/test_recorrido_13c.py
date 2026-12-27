"""La Horda · Del formulario del titular a las hojas. Solo datos ficticios."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
QUESTION = "¿Cuál de las dos salas ficticias tiene más turnos libres el lunes?"
ROOMS = ("Norte", "Sur")
USAGE = dict(input_tokens=10, cache_tokens=1, output_tokens=60)


def respuesta(context, model):
    """El doble solo conoce los mensajes que recibe del adaptador."""
    if "proposals" not in context:
        method = "Enumerar los turnos" if model == "deepseek-v4-flash" else "Revisar el calendario"
        return dict(schema_version=2, general_objective=method + " del lunes",
                    specific_objectives=["Contar las franjas sin reserva"],
                    activities=[dict(objective_index=0, text="Leer la agenda del lunes",
                                     criterion="Registrar el total de franjas libres")],
                    assumptions=[], sources=[])
    if "own_sequence" in context:
        target = next(p for p in context["proposals"] if p["sequence"] != context["own_sequence"])
        return dict(target=target["sequence"], action="ampliar",
                    reason="Conviene excluir las franjas de mantenimiento.",
                    evidence="El objetivo se refiere al lunes y la actividad cuenta franjas libres.")
    data = dict(selected=context["proposals"][0]["sequence"], scope="Agenda ficticia del lunes",
                reason="Contar cada sala permite comparar los totales sin sumar turnos de otras fechas.",
                closure_criteria=["Comprobar el total de turnos libres en la agenda"], dissent=[])
    if context["question"] == QUESTION:
        data["children"] = [
            dict(text=f"¿Cuántos turnos libres hay en la sala {room} el lunes?",
                 contribution=f"Aportar el total de la sala {room}", scope=f"Sala {room} el lunes",
                 general_objective=f"Contar los turnos disponibles en la sala {room}",
                 specific_objectives=[f"Revisar la agenda de la sala {room}"], assumptions=[],
                 closure_criteria=[f"Registrar el recuento de la sala {room}"])
            for room in ROOMS]
    else:
        data.update(assessment=dict(bounded=True, independent_check=True, little_gain=True),
                    assessment_reasons=dict(bounded="Una agenda y un día",
                                            independent_check="Otra persona puede repetir el recuento",
                                            little_gain="Subdividir repetiría la misma lectura"))
    return data


def recorrido(root, *, corte=False):
    from pruebas.test_portal_investigacion import Casos, _configurar
    _configurar(root)
    from django.db import transaction
    from kit.nucleo import instalar
    from servidor.administracion import actividad, estado
    from servidor.administracion.models import Project
    from servidor.agentes import catalogo, consumo, fundadores, presupuesto_real, conexion_real
    from servidor.agentes.models import FounderAttempt
    from servidor.investigacion.grafo import snapshot
    from servidor.investigacion.rondas import public_round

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
    print(f"P1 · {project.root.text}", flush=True)
    directory = instalar.private(root / "perfiles")
    ids = conexion_real._identificar(directory, {}, crear=True)
    profiles = presupuesto_real.perfiles()
    ids.update({k: sha256(k.encode()).hexdigest() for k in catalogo.FOUNDERS - ids.keys()})
    now = int(time())
    rates = {model: dict(version="ficticia", input=1, cache=1, output=1) for model in profiles.values()}
    catalogo.PROVIDER_RATES = {(model, "ficticia"): dict(provider="doble", rate=rate,
                                                        start=now - 100, end=now + 3600)
                               for model, rate in rates.items()}
    fundadores.connect(user=c.owner, project_id=pid, identities=ids, daily_tokens=1000000,
                       individual={ids[n]: 500000 for n in profiles}, period_start=now - 100,
                       period_end=now + 3600, included_micros=140 * fundadores.MICRO,
                       included_only=True, rates=rates, reason="Cuenta ficticia sin recarga")
    calls = []

    def transport(request):
        c.assertFalse(transaction.get_connection().in_atomic_block)
        context = json.loads(request["messages"][1]["content"])
        calls.append((request["model"], context))
        if corte:
            raise TimeoutError("Corte ficticio después de confirmar la reserva")
        data = respuesta(context, request["model"])
        return dict(model=request["model"], content=json.dumps(data), usage=USAGE.copy())

    transport.ficticio = True
    transport.local_only = True

    def panel():
        return c.html(c.client.get(c.url("control", project)))

    def change(action):
        view = estado.preview(pid, user=c.owner, action=action)
        estado.apply_change(pid, user=c.owner, action=action, reason="Intervención ficticia",
                            expected_sequence=view["sequence"], expected_fingerprint=view["fingerprint"])

    def worker():
        return conexion_real.conectado(directory, user=c.owner, transporte=transport,
                                       servicios=conexion_real._servicios(pid, c.owner))

    def step(w, state):
        result = w.paso()
        c.assertEqual(result["state"], state, (result, w.estados, len(calls)))
        count = "1 llamada ficticia" if len(calls) == 1 else f"{len(calls)} llamadas ficticias"
        print(f"{conexion_real.TEXTOS[state]} · {count}", flush=True)

    with worker() as w:
        step(w, "waiting")
        c.assertTrue(w.estados["presencia"]["ready"], w.estados)
        c.assertFalse(conexion_real.estado_transporte()["ready"])
        c.assertIn('data-perfil="Atlas" data-conectado="1"', panel())
        c.assertIn('data-perfil="Nara" data-conectado="1"', panel())
        fields = c.form(c.manage(project), "connect_real", project)
        c.assertIsNotNone(fields)
        fields.update(real_daily_tokens="1000000", real_limit_Atlas="500000", real_limit_Nara="500000")
        c.assertEqual(c.client.post(c.url("connect_real", project), fields).status_code, 302)
        fields = c.form(c.manage(project), "prepare_real", project)
        c.assertIsNotNone(fields)
        fields.update(real_minutes="10", real_tokens="30000", real_margin="100", real_children="1")
        html = c.html(c.client.post(c.url("prepare_real", project), fields))
        confirmation = c.form(html, "start_real", project)
        c.assertIsNotNone(confirmation)
        start = c.url("start_real", project)
        other = c.login(c.other)
        token = c.form(c.manage(project, other), "language")["csrfmiddlewaretoken"]
        c.assertEqual(other.post(start, dict(confirmation, csrfmiddlewaretoken=token)).status_code, 403)
        c.assertEqual(c.client.post(start, {}).status_code, 403)
        step(w, "waiting")
        c.assertEqual(calls, [])
        c.assertEqual(c.client.post(start, confirmation).status_code, 302)
        c.assertEqual(c.client.post(start, confirmation).status_code, 302)
        c.manage(project)
        c.assertEqual(calls, [])
        c.assertEqual(len(c.rows(project, "real.permit")), 1)
        print("Autorización del titular confirmada · 0 llamadas previas", flush=True)
        if corte:
            step(w, "blocked")
    if corte:
        with worker() as w:
            step(w, "blocked")
        c.assertEqual(len(calls), 1)
        attempt = FounderAttempt.objects.get(project_id=pid)
        c.assertEqual(attempt.state, "incierto")
        c.assertIsNone(attempt.usage)
        c.assertIsNone(attempt.reconciled_at)
        balance = fundadores._Book(None).balance()[0]
        c.assertEqual(balance["spent_micros"], 0)
        c.assertEqual(balance["reserved_micros"], 30100)
        c.assertFalse(c.rows(project, "round.initial"))
        print("Reserva incierta protegida tras reconectar, sin reenvío ni cargo confirmado.")
        return

    # El permiso del titular sobrevive al cierre de la primera conexión.
    with worker() as w:
        for code in ("P1", "P2", "P3"):
            graph = snapshot(pid)
            eid = graph.nodes[code]["event_id"]
            print(f"{code} · {graph.nodes[code]['text']}", flush=True)
            for index in range(2):
                step(w, "proposed")
                c.assertNotIn("proposals", calls[-1][1])
                c.assertFalse((public_round(pid, eid) or {}).get("proposals"))
                if code == "P1":
                    html = panel()
                    c.assertEqual(html.count("Original cerrado"), index + 1)
                    c.assertNotIn("Enumerar los turnos del lunes", html)
                    if index == 0:
                        change("pause")
                        step(w, "waiting")
                        c.assertEqual(len(calls), 1)
                        change("resume")
            step(w, "revealed")
            if code == "P1":
                c.assertEqual(panel().count("Original abierto"), 2)
            step(w, "discussed")
            if code == "P1":
                c.assertIn("Conviene excluir las franjas de mantenimiento.", panel())
            debate = public_round(pid, eid)
            c.assertEqual(len(debate["proposals"]), 2)
            comment, = debate["comments"]
            target = next(p for p in debate["proposals"] if p["sequence"] == comment["target"])
            c.assertNotEqual(comment["actor"], target["actor"])
            c.assertEqual({p["actor"] for p in debate["proposals"]}, {ids[n] for n in profiles})
            goals = {p["proposal"]["general_objective"] for p in debate["proposals"]}
            c.assertEqual(len(goals), 2)
            for p in debate["proposals"]:
                c.assertTrue(p["proposal"]["specific_objectives"])
                c.assertTrue(p["proposal"]["activities"])
            step(w, "split" if code == "P1" else "atomic")
        step(w, "published")
        c.assertEqual(panel().count('data-tipo="offer"'), 2)
        step(w, "idle")
    with worker() as w:
        step(w, "idle")
    c.assertEqual(len(calls), 12)
    graph = snapshot(pid)
    c.assertEqual({k: v["decision"] for k, v in graph.nodes.items()},
                  dict(P1="split", P2="atomic", P3="atomic"))
    offers = [r.event_id for r in c.rows(project, "market.publish") if r.data["role"] != "round_proposal"]
    c.assertCountEqual(offers, [graph.nodes[q]["event_id"] for q in ("P2", "P3")])
    attempts = list(FounderAttempt.objects.filter(project_id=pid))
    c.assertEqual(len(attempts), 12)
    c.assertEqual(len({a.reservation_id for a in attempts}), 12)
    c.assertEqual({a.holder_id for a in attempts}, {ids[n] for n in profiles})
    for attempt in attempts:
        c.assertIsNotNone(attempt.reconciled_at)
        for key, value in USAGE.items():
            c.assertEqual(attempt.usage[key], value)
    book = fundadores._Book(None)
    for attempt in attempts:
        record = book.phase_run(attempt.run_id)
        c.assertEqual(record["turno"]["agent_id"], attempt.holder_id)
        c.assertEqual(record["turno"]["model"], next(profiles[n] for n in profiles if ids[n] == attempt.holder_id))
        c.assertEqual(book.settlement(attempt.run_id)["micros"], sum(USAGE.values()))
    amount, by_agent, _, pending = book.balance()
    c.assertFalse(pending)
    c.assertFalse(amount["suspended"])
    cost = sum(USAGE.values())
    c.assertEqual(amount["spent_micros"], 12 * cost)
    c.assertEqual(by_agent, {ids[n]: 6 * cost for n in profiles})
    coverage, waiting, missing = consumo.coverage_and_pending_at_cut(pid, graph.cut)
    c.assertFalse(waiting or missing)
    c.assertEqual(coverage["unreported_reservations"], 0)
    c.assertEqual(coverage["founders"]["measured"], cost * 12)
    authors = actividad.founder_activity(project, graph.cut)["authors"]
    c.assertEqual(len(authors), 2)
    c.assertEqual({a["actor"]: a["measured"] for a in authors}, by_agent)
    for author in authors:
        c.assertEqual(author["measured_runs"], 6)
        for key in ("unknown_runs", "unreported", "reserved", "pending_runs"):
            c.assertEqual(author[key], 0, key)
    actual = consumo.por_fase_en_corte(pid, graph.cut)
    c.assertEqual({k: v["measured"] for k, v in actual.items()},
                  dict(proponer=6 * cost, criticar=3 * cost, decidir=3 * cost))
    c.assertTrue(all(v["pending_runs"] == 0 and v["reserved_micros"] == 0 for v in actual.values()))
    from pruebas.relevo_recorrido import verificar
    verificar(c, root, project)
    c.assertEqual(len(calls), 12)
    c.assertEqual(fundadores._Book(None).balance()[0]["spent_micros"], amount["spent_micros"])
    print("Consumo conciliado por fundador")
    for name in sorted(profiles):
        print(f"  {name} · {by_agent[ids[name]]} tokens ficticios")
    print("Relevo sin cuenta y recuperación del comprobante verificados.")
    print("Verificadas dos hojas y dos ofertas con doce intentos conciliados.")


class Recorrido(unittest.TestCase):
    def test_del_portal_a_dos_hojas(self):
        self.ensayo("normal", "Verificadas dos hojas")

    def test_interrupcion_despues_de_reservar(self):
        self.ensayo("corte", "Reserva incierta protegida")

    def ensayo(self, modo, marca):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, "-B", "-m", "pruebas.test_recorrido_13c", directory, modo],
                                    env=dict(PATH=os.defpath, HOME=directory, TMPDIR=directory,
                                             LA_HORDA_SOLO_FICTICIOS="1", PYTHONUTF8="1"),
                                    cwd=ROOT, capture_output=True, text=True, timeout=240)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(marca, result.stdout)


if __name__ == "__main__":
    if os.environ.get("LA_HORDA_SOLO_FICTICIOS") != "1":
        raise SystemExit("Solo se admite el proceso aislado con datos ficticios.")

    def local(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.bind", "socket.sendto", "socket.sendmsg"}:
            raise RuntimeError("Red deshabilitada durante el recorrido")

    sys.addaudithook(local)
    with tempfile.TemporaryDirectory(dir=sys.argv[1]) as path:
        recorrido(Path(path), corte=sys.argv[2] == "corte")
