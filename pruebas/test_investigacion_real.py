"""La Horda. Contratos de P07 con historial y transacciones privados en un hijo."""
import json
import subprocess
import sys
from types import SimpleNamespace as Datos
import unittest
from unittest.mock import patch


class InvestigacionReal(unittest.TestCase):
    def hijo(self, caso):
        script = "from pruebas.test_investigacion_real import escenario; escenario(%r)" % caso
        result = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True,
                                encoding="utf-8", env={"LA_HORDA_SOLO_FICTICIOS": "1", "PYTHONUTF8": "1"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_hijo_aislado_y_adaptador_autentico_con_doble_marcado(self):
        with patch.object(subprocess, "run", wraps=subprocess.run) as lanzar:
            self.hijo("adaptador")
        self.assertEqual(set(lanzar.call_args.kwargs["env"]), {"LA_HORDA_SOLO_FICTICIOS", "PYTHONUTF8"})

    def test_rechaza_produccion_directa_y_delegada_antes_de_reservar(self):
        self.hijo("delegados")

    def test_cambio_de_delegado_entre_reserva_y_envio(self):
        self.hijo("sustitucion")

    def test_truncamiento_medido_sin_reenvio(self):
        self.hijo("truncado")

    def test_peticion_sustituida_no_acredita_consumo(self):
        self.hijo("peticion_ajena")

    def test_modelo_ajeno_no_acredita_consumo(self):
        self.hijo("modelo_ajeno")

    def test_original_con_autor_inyectado_se_liquida_sin_deposito(self):
        self.hijo("autor_ajeno")

    def test_p1_ciega_reinicio_refutacion_y_decision(self):
        self.hijo("ronda")

    def test_pausa_entre_pasos_y_durante_el_envio(self):
        self.hijo("pausa")

    def test_reserva_caducada_antes_del_deposito(self):
        self.hijo("vence")

    def test_consumo_conocido_con_texto_invalido(self):
        self.hijo("texto")

    def test_incertidumbre_sin_segundo_envio(self):
        self.hijo("incierto")

    def test_corte_ajeno(self):
        self.hijo("corte")

    def test_asiento_de_otra_peticion_con_la_misma_plaza(self):
        self.hijo("asiento_ajeno")

    def test_rechazar_una_plaza_o_un_asiento_ajeno_revierte_ambos(self):
        for caso in ("sin_plaza", "otro_libro", "movimiento_extra", "misma_reserva"):
            with self.subTest(caso=caso):
                self.hijo(caso)

    def test_no_inferir_si_el_fondo_devuelve_otra_reserva(self):
        self.hijo("otra_reserva")

    def test_revocacion_durante_el_envio(self):
        self.hijo("revocar")

    def test_division_no_habilita_hijas_sin_permiso(self):
        self.hijo("division")

    def test_sin_permiso_sin_transaccion_y_solo_ficticios(self):
        self.hijo("barreras")

    def test_rechaza_autocritica_y_disenso_omitido(self):
        self.hijo("disenso")

    def test_permiso_real_sin_convocatoria_previa(self):
        self.hijo("convocar")

    def test_cambio_de_perfil_despues_de_reservar(self):
        self.hijo("perfil")

    def test_medicion_con_texto_rechazado_por_el_adaptador(self):
        self.hijo("vacio")

    def test_caducidad_del_permiso_durante_la_critica(self):
        self.hijo("caduca_critica")

    def test_ayuda_unica_desde_cada_fase_tras_reinicio(self):
        for fase in ("proponer", "criticar", "decidir"):
            with self.subTest(fase=fase):
                self.hijo("ayuda_" + fase)

    def test_division_con_permiso_solo_reanuda_la_hija_de_esa_version(self):
        self.hijo("hijas")

    def test_reserva_del_ultimo_saldo_y_tarifa_que_pierde_vigencia(self):
        self.hijo("saldo")
        self.hijo("tarifa")


def escenario(caso):
    from django.conf import settings
    # P01 invoca el doble en otro hilo. Las conexiones de ambos hilos
    # comparten únicamente la base en memoria de este proceso hijo.
    settings.configure(
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3",
                               "NAME": "file:p07?mode=memory&cache=shared", "OPTIONS": {"uri": True}}},
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth", "servidor.telemetria",
                        "servidor.administracion", "servidor.investigacion", "servidor.agentes"],
        USE_TZ=True,
    )
    import django
    django.setup()
    from django.db import connection, models, transaction
    from contextlib import contextmanager
    from importlib import reload
    from time import time
    from servidor import administracion, agentes
    # Cargar el submódulo antes de instalar el doble: la primera importación
    # de plan_real no debe reemplazar el atributo parcheado del paquete.
    from servidor.administracion import activacion_real, moderacion
    from servidor.agentes import ejecucion, fundadores, investigacion_real as real, mercado, planificacion
    from servidor.investigacion import acciones, deliberacion, estructura, motor, rondas
    from kit.adaptadores import nan_fundadores

    class Asiento(models.Model):
        sequence = models.AutoField(primary_key=True)
        event_id = models.CharField(max_length=64)
        actor_id = models.CharField(max_length=128)
        kind = models.CharField(max_length=64)
        data = models.JSONField()

        class Meta:
            app_label = "historial_privado"

    from servidor.administracion.models import Project
    from servidor.telemetria.models import QuestionEvent

    with connection.schema_editor() as editor:
        editor.create_model(QuestionEvent)
        editor.create_model(Project)
        editor.create_model(Asiento)

    check = unittest.TestCase()
    check.assertTrue(nan_fundadores.solo_ficticios())
    pid, eid = "proyecto-ficticio", "evento-ficticio"
    user = Datos(is_active=True, refresh_from_db=lambda: None, get_session_auth_hash=lambda: "ficticio")
    root = QuestionEvent.objects.create(pk=eid, project_id=pid, question_id="P1", version=1,
                                        author_id="titular", rule_version=1,
                                        text="¿Qué color tiene la ficha ficticia?")
    project = Project.objects.create(pk=pid, root=root,
                    settings_snapshot=dict(trial=dict(simulated_agents=False), tree=dict(initial_depth=1),
                                           template=dict(id="prueba", version=1), autonomy=dict(mode="prueba"),
                                           deliberation=dict(participation_threshold=2)))
    node = dict(event_id=eid, question_id="P1", version=1, decision=None, text="¿Qué color tiene la ficha ficticia?")
    grant = dict(project_id=pid, event_id=eid, target_version="V1", execution_id="ejecucion-ficticia",
                 permission_sequence=3, estimated_minutes=10, estimated_tokens=9000, margin=100,
                 allow_children=caso == "hijas")
    task = dict(event_id=eid, target_version="V1", question_id="P1", planning_start=1, task_id="tarea",
                task_version="t1", estimated_minutes=10, estimated_tokens=9000, role="round_proposal")
    profiles = {"Atlas": "deepseek-v4-flash", "Nara": "qwen4-max"}
    cards = [dict(name=name, model=model, agent_id="id-" + name, expires_at=int(time()) + 600)
             for name, model in profiles.items()]
    grant.update(mode="real", question_id="P1", origin=dict(kind="owner", depth=0),
                 expires_at=int(time()) + 600, settings_sha256=ejecucion._digest(project.settings_snapshot),
                 identities={c["name"]: c["agent_id"] for c in cards}, models=profiles.copy())
    enabled = True
    active = True
    calls, claims, settled, leases = [], {}, {}, {}
    tasks = {task["task_id"]: task}
    permissions = {eid: grant}

    def timeline(project_id, *, event_id=None, until=None):
        check.assertEqual(project_id, pid)
        rows = Asiento.objects.order_by("sequence")
        if event_id is not None:
            rows = rows.filter(event_id=event_id)
        if until is not None:
            rows = rows.filter(sequence__lte=until)
        return rows

    def append(owner, event_id, *, kind, actor_id, data, **kwargs):
        return Asiento.objects.create(kind=kind, actor_id=actor_id, event_id=event_id, data=data)

    def add(kind, data, actor="titular"):
        return append(project, eid, kind=kind, actor_id=actor, data=data)

    add("round.start", dict(criteria="Comparar dos fichas", background="" if caso == "convocar" else "Juego ficticio"))
    if caso == "convocar":
        add("real.intent", {})
    else:
        add("market.publish", task)
    add("real.permit", grant)

    def enable(project_id, event_id, *, actor, now, **limits):
        check.assertTrue(connection.in_atomic_block)
        check.assertEqual((project_id, event_id, actor), (pid, eid, "titular"))
        check.assertEqual(limits, {k: grant[k] for k in ("estimated_minutes", "estimated_tokens", "margin")})
        add("planning.enable", limits)
        add("market.publish", task)
        return dict(status="open", task_id=task["task_id"], task_version=task["task_version"])

    @contextmanager
    def editing(project_id):
        with transaction.atomic():
            yield project

    def snapshot(project_id):
        decision = timeline(pid).filter(kind="tree.decision").last()
        nodes = {"P1": dict(node, decision=decision.data["decision"] if decision else None)}
        children = []
        if decision:
            for child in decision.data["children"]:
                question = child["question_id"]
                children.append(question)
                nodes[question] = dict(child, version=1, decision=None)
        return Datos(project_id=pid, cut=timeline(pid).last().sequence, root="P1", changes=[],
                     nodes=nodes, children={"P1": children})

    entries, runs = {}, {}

    @transaction.atomic(durable=True)
    def reserve(turn, *, user, vincular):
        check.assertEqual(turn["cut"], timeline(pid).last().sequence)
        uid = turn["request_id"]
        rid = "libro-" + turn["run_id"]
        if uid in claims:
            return dict(reservation_id=rid, claimed=False)
        claims[uid] = turn.copy()
        at, entry = int(time()), len(claims)
        entries["start", turn["run_id"]] = entry
        runs[turn["run_id"]] = dict(turno=turn.copy(), reservation_id=rid, at=at)
        append(project, turn["event_id"], kind="usage.founder", actor_id=turn["agent_id"],
               data=dict(entry=entry + 1 if caso == "otro_libro" else entry, at=at))
        if caso == "movimiento_extra":
            add("otro", {})
        if turn["phase"] != "proponer":
            check.assertNotIn("task_id", turn)
        vincular(project, rid)
        return dict(reservation_id="otra" if caso == "otra_reserva" else rid, claimed=True)

    def select(project_id, *, session, event_id, task_id, known_task_version):
        check.assertTrue(connection.in_atomic_block)
        check.assertEqual((project_id, event_id, known_task_version), (pid, tasks[task_id]["event_id"], "t1"))
        return dict(tasks[task_id], slot_ids=[] if caso == "sin_plaza" else ["plaza"])

    def reserve_task(project_id, *, session, task_id, task_version, role, slot_id, founder):
        check.assertTrue(connection.in_atomic_block)
        check.assertEqual((project_id, task_version, role, slot_id, founder),
                          (pid, "t1", "round_proposal", "plaza", True))
        turn = runs[session.session_id.removeprefix("real-")]["turno"]
        check.assertEqual(turn["phase"], "proponer")
        rid = ("libro-" if caso == "misma_reserva" else "plaza-") + turn["run_id"]
        lease = dict(tasks[task_id], reservation_id=rid, founder=True, released=False, slot_id=slot_id,
                     expires_at=int(time()) + 600, session_id=session.session_id, agent_id=session.agent_id)
        leases[rid] = lease
        movement = dict(lease, request_id="otro-intento") if caso == "asiento_ajeno" else lease
        append(project, turn["event_id"], kind="market.reserve", data=movement, actor_id=turn["agent_id"])
        if caso == "perfil":
            cards[0]["agent_id"] = "otro-agente"
        if caso == "sustitucion":
            transport.__wrapped__ = lambda request: None
        return lease

    uncertain = []

    def mark(turn, *, reservation_id, usage):
        check.assertEqual(claims[turn["request_id"]], turn)
        check.assertEqual(reservation_id, "libro-" + turn["run_id"])
        check.assertIsNone(usage)
        uncertain.append(reservation_id)
        return True

    @transaction.atomic(durable=True)
    def settle(turn, *, reservation_id, usage, depositar):
        check.assertEqual(claims[turn["request_id"]], turn)
        check.assertEqual(reservation_id, "libro-" + turn["run_id"])
        check.assertNotIn(reservation_id, settled)
        outcome = depositar(project)
        settled[reservation_id] = usage
        append(project, turn["event_id"], kind="usage.founder", actor_id=turn["agent_id"],
               data=dict(entry=1000 + len(settled), at=int(time())))
        return outcome

    def debate(*args, **kwargs):
        rows = timeline(pid)
        opening = rows.get(kind="round.reveal")
        return dict(opening=dict(sequence=opening.sequence),
                    proposals=[dict(actor=r.actor_id, sequence=r.sequence, proposal=r.data)
                               for r in rows.filter(kind="round.initial")],
                    comments=[dict(r.data, actor=r.actor_id, sequence=r.sequence)
                              for r in rows.filter(kind="round.comment")])

    def discuss(*args, actor_id, target, action, comment, evidence):
        return add("round.comment", dict(target=target, action=action, reason=comment, evidence=evidence), actor_id)

    def decision(*args, actor_id, dissent, **kwargs):
        children = kwargs.get("children", [])
        kind = "split" if children else "atomic"
        return add("tree.decision", dict(decision=kind, children=children, dissent=dissent), actor_id)

    def children(pid, eid, selected, items):
        return [dict(item, question_id=f"P{i}", event_id=f"hija-{i}") for i, item in enumerate(items, 2)]

    def required(*args, **kwargs):
        return [] if timeline(pid).filter(kind="market.publish", data__task_id="hoja").exists() else [dict(event_id=eid)]

    def publish(project_id, *, user, cut, work, reuse_published):
        check.assertEqual(cut, timeline(pid).last().sequence)
        check.assertEqual(set(work), {eid})
        add("market.publish", dict(task_id="hoja"))

    activation = Datos(permiso=lambda p, e, **kw: permissions.get(e) if enabled else None,
                       presencia=lambda *a, **kw: cards)

    def coverage(project_id, *, user):
        if caso == "saldo" and claims:
            return dict(ready=False, reason="daily_limit")
        return dict(ready=True, reason="")

    def conditions(book, project_id):
        check.assertTrue(connection.in_atomic_block)
        return "unverified_rate" if caso == "tarifa" and calls else ""

    from servidor.agentes.presupuesto_real import modelos_validos
    budget = Datos(perfiles=lambda: profiles, modelos_validos=modelos_validos,
                   comprobar=coverage, _condiciones=conditions,
                   _reservar=reserve, _conciliar=settle, conciliar=mark)
    # Observar el contrato de P02 sin sustituir la preparación ni el intérprete.
    phases = {name: patch.object(deliberacion, name, wraps=getattr(deliberacion, name)).start()
              for name in ("proponer", "criticar", "decidir", "interpretar")}

    # Todos los dobles viven exclusivamente en el proceso hijo. Mantener el
    # ORM, los acuses, las validaciones O07 y el motor reales.
    for module, name, value in (
        (administracion, "activacion_real", activation), (agentes, "presupuesto_real", budget),
        (fundadores, "_Book", lambda now: Datos(project_profiles={pid: dict(project_id=pid, models=profiles.copy())},
                                               phase_run=runs.get, _phase_entries=entries,
                                               settlement=lambda run: settled.get("libro-" + run))),
        (acciones, "timeline", timeline), (acciones, "editing", editing), (acciones, "append", append),
        (ejecucion, "timeline", timeline), (ejecucion, "require_administrator", lambda u: "titular"),
        (ejecucion, "snapshot", snapshot), (planificacion, "_enable", enable),
        (planificacion, "_block", lambda *a: None),
        (planificacion, "timeline", timeline), (planificacion, "append", append),
        (planificacion, "snapshot", snapshot), (planificacion, "project_state", lambda *a, **kw: "active"),
        (planificacion, "_store_proposal", lambda p, e, actor_id, proposal:
            append(p, e, kind="round.initial", actor_id=actor_id, data=proposal)),
        (planificacion, "channel_restricted", lambda *a: False), (moderacion, "channel_restricted", lambda *a: False),
        (planificacion.FounderEvent, "owns_identity", lambda actor: True),
        (mercado, "_state", lambda *a: (tasks, leases, int(time()))),
        (mercado, "select_task", select), (mercado, "reserve_task", reserve_task),
        (mercado, "_owned", lambda leases, rid, session, now: leases[rid]),
        (mercado, "_validate_task", lambda *a: snapshot(pid)),
        (mercado, "estimates_required", required), (mercado, "publish_real_tasks", publish),
        (estructura, "proposed_children", children),
        (rondas, "public_round", debate), (rondas, "discuss", discuss), (estructura, "decide", decision),
        (rondas, "reveal", lambda *a, **kw: add("round.reveal", {})),
    ):
        patch.object(module, name, value, create=True).start()

    def reiniciar():
        reload(real)
        real.require_administrator = lambda u: "titular"
        real.snapshot = snapshot
        real.project_state = lambda *a, **kw: "active" if active else "paused"
        real.availability = lambda p, *, graph: {q: {"ready": True} for q in graph.nodes}
        real.FounderFund = unittest.mock.Mock()

    reiniciar()
    usage = dict(input_tokens=10, cache_tokens=1, output_tokens=60)
    original = dict(schema_version=2, general_objective="Examinar la ficha", specific_objectives=["Verificar el color"],
                    activities=[dict(objective_index=0, text="Observar la ficha", criterion="Registrar el color")],
                    assumptions=[], sources=[])
    atomic = dict(scope="Una ficha", reason="Hay una sola observación", closure_criteria=["Anotar el color"],
                  dissent=["El reverso podría tener otro color."],
                  assessment=dict(bounded=True, independent_check=True, little_gain=True),
                  assessment_reasons=dict(bounded="Una sola ficha", independent_check="Se puede volver a mirar",
                                          little_gain="Duplicaría la lectura"))

    # El proxy connection dentro del transporte corresponde al hilo de P01.
    # Observar también el estado de quien espera, sin usar su conexión para E/S.
    caller_db = transaction.get_connection()

    def transport(request):
        nonlocal active, enabled
        check.assertFalse(caller_db.in_atomic_block)
        check.assertTrue(caller_db.autocommit)
        check.assertFalse(connection.in_atomic_block)
        check.assertTrue(connection.get_autocommit())
        turn = claims[request["request_id"]]
        check.assertEqual(request["model"], turn["model"])
        check.assertTrue(0 < request["max_tokens"] < turn["estimated_tokens"])
        context = phases[turn["phase"]].call_args.args[0]
        check.assertNotIn("id-Atlas", json.dumps(request["messages"]))
        check.assertNotIn("id-Nara", json.dumps(request["messages"]))
        calls.append(context)
        if caso == "incierto":
            raise TimeoutError
        if caso == "truncado":
            raise nan_fundadores.SalidaInvalida("Truncamiento ficticio", usage)
        if caso == "peticion_ajena":
            request["request_id"] = "otra-peticion"
        if caso == "modelo_ajeno":
            return dict(model=profiles["Nara"], usage=usage, content=json.dumps(original))
        if caso == "vence":
            leases["plaza-" + turn["run_id"]]["expires_at"] = int(time())
        if caso == "corte":
            add("cambio", {})
        if caso == "revocar":
            enabled = False
        if caso == "pausa":
            active = False
        if caso == "vacio":
            return dict(model=request["model"], usage=usage, content="")
        if turn["phase"] == "proponer":
            data = dict(original, general_objective="Observar la cara " + str(len(calls)))
            if caso == "autor_ajeno":
                data["agent_id"] = "otro-autor"
        elif turn["phase"] == "criticar":
            target = context["proposals"][0]["sequence"]
            data = dict(target=target, action="refutar", reason="Solo se observó una cara.",
                        evidence=f"Propuesta {target}, objetivo general: Observar la cara 1.")
            if caso == "caduca_critica":
                grant["expires_at"] = int(time())
        else:
            data = dict(atomic, selected=context["proposals"][0]["sequence"])
            if caso in ("division", "hijas"):
                del data["assessment"], data["assessment_reasons"]
                data["children"] = [
                    dict(text=f"¿Qué color tiene la cara {i}?", scope=f"Cara {i}", contribution="Contrastar",
                         general_objective=f"Examinar la cara {i}", specific_objectives=["Mirar"], assumptions=[],
                         closure_criteria=["Indicar el color"]) for i in (1, 2)]
        return dict(model=request["model"], usage=usage, content="{" if caso == "texto" else json.dumps(data))

    transport.local_only = True
    transport.ficticio = True

    def paso(state):
        outcome = real.paso(pid, user=user, transporte=transport)
        check.assertEqual(outcome["state"], state, outcome)
        check.assertEqual(set(outcome), {"state", "reason"})

    if caso == "adaptador":
        from threading import current_thread

        caller = current_thread()
        envios = []

        def doble(request):
            envios.append((current_thread(), request["request_id"]))
            return transport(request)

        doble.local_only = doble.ficticio = True
        result = real.paso(pid, user=user, transporte=doble)
        check.assertEqual(result, dict(state="proposed", reason=""))
        check.assertEqual(len(envios), 1)
        check.assertIsNot(envios[0][0], caller)
        check.assertEqual([envios[0][1]], list(claims))
        check.assertEqual(list(settled.values()), [usage])
        phases["interpretar"].assert_called_once()
        return
    if caso == "delegados":
        from functools import partial

        def prohibido(request):
            calls.append("destino prohibido")

        prohibido.produccion = True
        prohibido.local_only = prohibido.ficticio = True
        delegado = partial(prohibido)
        delegado.local_only = delegado.ficticio = True
        transport.__wrapped__ = prohibido
        for destino in (prohibido, delegado, transport):
            result = real.paso(pid, user=user, transporte=destino)
            check.assertEqual(result["state"], "blocked")
        del transport.__wrapped__
        del transport.ficticio
        paso("blocked")
        check.assertFalse(claims or calls or settled)
        return
    if caso in ("sin_plaza", "otro_libro", "movimiento_extra", "misma_reserva"):
        paso("blocked")
        check.assertFalse(timeline(pid).filter(sequence__gt=3).exists())
        check.assertFalse(calls or settled)
        return
    if caso in ("sustitucion", "asiento_ajeno", "otra_reserva"):
        if caso == "sustitucion":
            transport.__wrapped__ = lambda request: None
        paso("blocked")
        reiniciar()
        paso("blocked")
        check.assertEqual(len(claims), 1)
        check.assertFalse(calls or settled)
        return
    if caso == "saldo":
        paso("proposed")
        check.assertEqual(list(settled.values()), [usage])
        paso("blocked")
        check.assertEqual(len(calls), 1)
        return
    if caso.startswith("ayuda_"):
        phase = caso.removeprefix("ayuda_")
        if phase != "proponer":
            paso("proposed")
            paso("proposed")
            paso("revealed")
        if phase == "decidir":
            paso("discussed")
        # Entrada ya interpretada en la frontera de persistencia de P07.
        step = real._elegir(project, snapshot(pid), user)
        check.assertEqual(step.turn["phase"], phase)
        payload = dict(human_help={"question": "¿Qué cara de la ficha debe observarse?"})
        with editing(pid):
            result = real._guardar(project, step, "reserva-ficticia", None, payload)
            check.assertEqual(result["state"], "waiting")
            motor.registrar_ayuda_real(project, step.turn, "reserva-ficticia", payload)
        previous = len(calls)
        reiniciar()
        paso("waiting")
        with editing(pid):
            motor.registrar_ayuda_real(project, step.turn, "reserva-ficticia", payload)
            with check.assertRaises(ValueError):
                motor.registrar_ayuda_real(project, step.turn, "otra-reserva", payload)
        check.assertEqual(len(calls), previous)
        entry = timeline(pid).get(kind="real.human_help")
        check.assertEqual(entry.data["request_id"], step.turn["request_id"])
        check.assertEqual(entry.data["phase"], phase)
        return
    if caso == "convocar":
        paso("proposed")
        check.assertEqual(calls[0]["criteria"], ["Comparar dos fichas"])
        check.assertEqual(calls[0]["background"], [])
        check.assertEqual(timeline(pid).filter(kind="market.publish").count(), 1)
        check.assertFalse(timeline(pid).filter(kind="execution.start").exists())
        reiniciar()
        paso("proposed")
        check.assertEqual(timeline(pid).filter(kind="planning.enable").count(), 1)
        return
    if caso == "perfil":
        paso("blocked")
        check.assertEqual(len(claims), 1)
        check.assertFalse(calls)
        return
    if caso == "barreras":
        enabled = False
        paso("waiting")
        enabled = True
        with transaction.atomic():
            paso("blocked")
        grant["margin"] = True
        paso("blocked")
        grant["margin"] = 100
        cards[0]["expires_at"] = int(time())
        paso("blocked")
        cards[0]["expires_at"] = int(time()) + 600
        transport.local_only = False
        paso("blocked")
        transport.local_only = True
        project.settings_snapshot["trial"]["simulated_agents"] = True
        paso("blocked")
        check.assertFalse(claims or calls)
        return
    if caso == "pausa":
        active = False
        paso("waiting")
        check.assertFalse(claims)
        active = True
    if caso in ("ronda", "disenso", "division", "hijas", "caduca_critica"):
        paso("proposed")
        reiniciar()
        active = False
        paso("waiting")
        active = True
        paso("proposed")
        check.assertEqual(calls[0], calls[1])
        check.assertEqual(calls[0]["criteria"], ["Comparar dos fichas"])
        check.assertEqual(calls[0]["background"], ["Juego ficticio"])
        check.assertNotIn("proposals", calls[1])
        paso("revealed")
        check.assertEqual(len(calls), 2)
        if caso == "caduca_critica":
            paso("blocked")
            reiniciar()
            paso("blocked")
            check.assertEqual(len(settled), 3)
            check.assertEqual(len(calls), 3)
            check.assertFalse(timeline(pid).filter(kind="round.comment").exists())
            return
        paso("discussed")
        check.assertEqual(calls[2]["own_sequence"], calls[2]["proposals"][1]["sequence"])
        check.assertNotIn("id-Atlas", json.dumps(calls))
        if caso == "disenso":
            with check.assertRaises(ValueError):
                motor.validar_aporte("criticar", dict(target=calls[2]["proposals"][0]["sequence"],
                                                      action="refutar", reason="Motivo", evidence="Dato"),
                                     dict(calls[2], own_sequence=999))
            with check.assertRaises(ValueError):
                motor.validar_aporte("criticar", dict(target=calls[2]["own_sequence"], action="refutar",
                                                      reason="Motivo", evidence="Dato"), calls[2])
            with check.assertRaises(ValueError):
                motor.validar_aporte("decidir", dict(atomic, selected=calls[2]["proposals"][0]["sequence"],
                                                     dissent=[]), dict(calls[2], comments=[dict(action="refutar")]))
            return
        reiniciar()
        if caso == "hijas":
            paso("split")
            split = timeline(pid).get(kind="tree.decision")
            for child in split.data["children"]:
                event = child["event_id"]
                opening = append(project, event, kind="round.start", actor_id="titular",
                                 data=dict(visible_from=split.sequence, criteria="Anotar el color", background=""))
                offer = dict(task, task_id=event, planning_start=opening.sequence,
                             event_id=event, question_id=child["question_id"])
                tasks[event] = offer
                append(project, event, kind="market.publish", actor_id="titular", data=offer)
            paso("waiting")
            check.assertEqual(len(calls), 4)
            permissions["hija-2"] = dict(grant, event_id="hija-2", question_id="P2",
                                         origin=dict(kind="division", parent_event_id=eid, depth=1))
            reiniciar()
            paso("proposed")
            check.assertEqual(calls[4]["question"], split.data["children"][0]["text"])
            check.assertNotIn("proposals", calls[4])
            check.assertEqual(timeline(pid, event_id="hija-2").filter(kind="planning.receipt").count(), 1)
            return
        if caso == "division":
            paso("split")
            paso("waiting")
            check.assertEqual(len(calls), 4)
            return
        paso("atomic")
        check.assertEqual([c.args[0] for c in phases["interpretar"].call_args_list],
                          ["proponer", "proponer", "criticar", "decidir"])
        check.assertEqual([c.kwargs["contexto"] for c in phases["interpretar"].call_args_list], calls)
        check.assertNotIn("own_sequence", calls[3])
        check.assertEqual(calls[3]["comments"][0]["action"], "refutar")
        paso("published")
        paso("idle")
        check.assertEqual(len(claims), 4)
        check.assertEqual(len(settled), 4)
        check.assertEqual(timeline(pid).filter(kind="planning.receipt").count(), 2)
        check.assertEqual(timeline(pid).filter(kind="market.reserve").count(), 2)
        check.assertEqual(timeline(pid).filter(kind="usage.founder").count(), 8)
        for receipt in timeline(pid).filter(kind="planning.receipt"):
            turn = claims[receipt.data["request_id"]]
            check.assertEqual(receipt.data["reservation_id"], "plaza-" + turn["run_id"])
            check.assertEqual(settled["libro-" + turn["run_id"]], usage)
        actions = list(timeline(pid).filter(kind="planning.action"))
        check.assertEqual([entry.data["phase"] for entry in actions], ["criticar", "decidir"])
        for entry in actions:
            turn = claims[entry.data["request_id"]]
            check.assertEqual(entry.actor_id, turn["agent_id"])
            check.assertEqual(entry.data["run_id"], turn["run_id"])
            check.assertEqual(settled[entry.data["reservation_id"]], usage)
        check.assertEqual(timeline(pid).filter(kind="tree.decision").count(), 1)
        return
    paso("blocked")
    reiniciar()
    active = True
    paso("waiting" if caso == "revocar" else "blocked")
    check.assertEqual(len(calls), 1)
    incierto = caso in ("incierto", "peticion_ajena", "modelo_ajeno")
    check.assertEqual(list(settled.values()), [] if incierto else [usage])
    check.assertEqual(len(uncertain), int(incierto))
    if incierto:
        phases["interpretar"].assert_not_called()
    if caso == "autor_ajeno":
        phases["interpretar"].assert_called_once()
    check.assertFalse(timeline(pid).filter(kind="round.initial").exists())
