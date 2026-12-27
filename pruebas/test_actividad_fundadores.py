"""P05 · Hitos, bloqueo, ramas y consumo por autor. Solo datos ficticios.

Las pruebas con Django se configuran en un hijo con base privada, nunca al
importar, siguiendo el patrón de pruebas.test_autonomia. No hay transporte de
producción: LA_HORDA_SOLO_FICTICIOS=1 y dobles inyectados en memoria.
"""
import os
import subprocess
import sys
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_CHILD = "LA_HORDA_FUNDADORES_CHILD"
_ROOT = Path(__file__).resolve().parents[1]
# Python termina con 1 si no encuentra el módulo. Reservar otros códigos.
_SETUP_FAILED, _CASE_FAILED = 3, 4


def _configurar():
    import django
    from django.conf import settings
    settings.configure(
        USE_TZ=True, SECRET_KEY="solo-ficticios",
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth",
                        "servidor.investigacion", "servidor.agentes", "servidor.administracion",
                        "servidor.telemetria"],
        LANGUAGE_CODE="es", LANGUAGES=[("es", "Spanish"), ("en", "English")],
        DEFAULT_AUTO_FIELD="django.db.models.AutoField",
    )
    django.setup()


def _obs(state, tokens=None, reserved=0):
    return SimpleNamespace(state=state, tokens=tokens, reserved_tokens=reserved)


class Historial(list):
    """Doble de lectura para los movimientos del proyecto y del libro del fondo."""

    def order_by(self, field):
        return Historial(sorted(self, key=lambda row: getattr(row, field)))

    def filter(self, *, kind=None, kind__in=None, sequence__lte=None):
        return Historial(row for row in self
                         if (kind is None or row.kind == kind)
                         and (kind__in is None or row.kind in kind__in)
                         and (sequence__lte is None or row.sequence <= sequence__lte))

    def values_list(self, *fields):
        from django.db.models import Case

        def value(row, field):
            if isinstance(field, Case):
                # La proyección del panel solo pide motivos de tipos públicos.
                # Admitir la misma condición que evalúa la base de datos.
                clause, = field.cases
                (lookup, kinds), = clause.condition.children
                if (lookup != "kind__in" or clause.condition.negated
                        or clause.result.name != "reason" or field.default.value is not None):
                    raise AssertionError("Proyección del historial desconocida")
                return getattr(row, "reason", None) if row.kind in kinds else None
            if field.startswith("data__"):
                return row.data.get(field.removeprefix("data__"))
            return getattr(row, field, None)
        return [tuple(value(row, field) for field in fields) for row in self]


class CasosDjango:
    """Se ejecutan solo en el hijo, con Django ya configurado."""

    def test_reasignacion_exige_version_fiable_y_conserva_la_plaza_de_hoja(self):
        from servidor.administracion import actividad

        for name, version, expected in (
            ("replica", True, []), ("replica", 1.0, []), ("replica", 2, []),
            ("replica", 1, ["plaza-1"]), ("leaf-P1", "", []), ("leaf-P1", 2, ["plaza-1"]),
        ):
            history = Historial(SimpleNamespace(
                sequence=n, kind="market.reserve", actor_id="externo", occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="evento", event__question_id="P1",
                data=dict(task_id=name, task_version=value, slot_id="misma", reservation_id=f"privada-{n}"))
                for n, value in enumerate((1, version), 1))
            with (self.subTest(tarea=name, version=version),
                  patch.object(actividad, "timeline", return_value=history)):
                first, second = actividad.feed("ficticio", 2)
                self.assertEqual([first], actividad.feed("ficticio", 1))
                self.assertEqual([a["clave"] for a in second["apuntes"] if a.get("retirar")], expected)
                self.assertEqual(second["apuntes"][-1]["clave"], "plaza-2")

    def test_reconexion_baja_cruzada_y_reasignacion_en_otro_evento(self):
        import json
        from servidor.administracion import actividad

        def alta(rid):
            return dict(reservation_id=rid, task_id="compartida", task_version="t1",
                        slot_id="privada-plaza", founder=True, role="round_proposal")

        primera, segunda, tercera, cuarta = map(alta, ("privada-a", "privada-b", "privada-c", "privada-d"))
        rows = [
            ("P1", "original", "market.reserve", "Atlas", primera),
            ("P2", "otra", "market.reserve", "Nara", segunda),
            ("P2", "otra", "market.release", "Atlas", primera),
            # La reformulación reutiliza el nombre de la plaza en otro evento.
            ("P1", "nueva", "market.reserve", "Nara", tercera),
            ("P1", "nueva", "market.expire", "sistema", primera),
            ("P1", "original", "market.release", "Atlas", primera),
            # La reasignación local sí retira la tercera. Su caducidad tardía
            # no afecta al nuevo titular.
            ("P1", "nueva", "market.reserve", "Atlas", cuarta),
            ("P1", "nueva", "market.expire", "sistema", tercera),
            ("P1", "nueva", "market.expire", "sistema", cuarta),
            ("P2", "otra", "market.release", "Nara", segunda),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id=event, event__question_id=question, data=data)
            for n, (question, event, kind, actor, data) in enumerate(rows, 1))
        views = []
        with patch.object(actividad, "timeline", return_value=history):
            for branch in (None, "P1", "P2"):
                snapshots = {cut: actividad.feed("ficticio", cut, branch) for cut in (2, 5, 6, 7, 8, 9, 10)}
                for secret in ("Atlas", "Nara", "privada-"):
                    self.assertNotIn(secret, repr(snapshots))
                for event in snapshots[10]:
                    if event["orden"] in (3, 5, 8):
                        self.assertNotIn("apuntes", event)
                views.append((branch, snapshots))

        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
const proyecto = "ficticio";
const turnos = () => new Promise(resolve => setImmediate(resolve));
async function reconectar([rama, fotos]) {
    const foto = corte => api.instantanea(proyecto, corte, fotos[corte], rama);
    const lecturas = [];
    let visible;
    const sondeo = api.crearSondeo({
        reloj: {setTimeout: () => 1, clearTimeout: () => {}},
        publicar: datos => { visible = datos; },
        transporte: ({desde, signal}) => new Promise(resolve => lecturas.push({desde, signal, resolve}))
    });
    sondeo.seleccionar(proyecto, null, foto(2));
    sondeo.desconectar();
    sondeo.actualizar();
    await turnos();
    assert.equal(lecturas[0].signal.aborted, true);
    assert.equal(lecturas[1].desde, 2);
    // Se recibe una foto truncada. La lectura cancelada tampoco puede
    // adelantar el corte a la baja legítima.
    lecturas[0].resolve(foto(6));
    lecturas[1].resolve(api.instantanea(proyecto, 5, fotos[5].slice(1), rama));
    await turnos();
    assert.equal(visible.estado, "recuperando");
    assert.equal(visible.resumen.corte, 2);
    for (const corte of [5, 6, 7, 8, 9, 10]) {
        const previo = visible.resumen;
        sondeo.actualizar();
        const {desde, resolve} = lecturas.at(-1);
        assert.equal(desde, corte === 5 ? null : previo.corte);
        resolve(desde === null ? foto(corte) : api.continuacion(proyecto, desde, corte,
            fotos[corte].filter(e => e.orden > desde), rama));
        await turnos();
        assert.equal(visible.estado, "vivo");
        assert.deepEqual(visible.resumen, foto(corte).resolver(proyecto, null, previo));
        const activas = [];
        if (rama !== "P2" && corte < 6) activas.push("plaza-1");
        if (rama !== "P1" && corte < 10) activas.push("plaza-2");
        if (rama !== "P2" && corte < 9) activas.push(corte < 7 ? "plaza-4" : "plaza-7");
        assert.deepEqual(visible.resumen.reservas.map(r => r.clave), activas);
    }
    sondeo.detener();
}
const vistas = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
Promise.all(vistas.map(reconectar)).catch(error => { console.error(error); process.exitCode = 1; });
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True, text=True,
                              timeout=15, input=json.dumps(views))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_reconexion_revision_historica_sin_version_no_abre_el_original(self):
        from servidor.administracion import actividad

        task = dict(task_id="comun", founder=False)
        original = dict(reservation_id="privada-original")
        review = dict(reservation_id="privada-revision")
        for actor, fields, visible in (
            ("lector", dict(role="review"), True),
            ("autor", dict(role="review"), False),
            ("lector", dict(role="review", agent_id="autor"), False),
            ("lector", dict(role="review", task_version=True), False),
            ("lector", dict(role="review", phase="proponer"), False),
            ("lector", {}, False),
        ):
            rows = [
                ("market.publish", "sistema", dict(task_id="comun", role="round_proposal")),
                ("market.reserve", "autor", dict(task, **original)),
                ("market.reserve", actor, dict(task, **review, **fields)),
                ("market.report", "autor", dict(original, tokens=137)),
                ("market.report", actor, dict(review, tokens=0, complete=True)),
                ("round.initial", "autor", dict(original, proposal="texto privado")),
                ("market.report", actor, dict(review, tokens=91)),
                ("round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "autor", dict(original, tokens=6, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=owner, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="evento", event__question_id="P1", data=data)
                for n, (kind, owner, data) in enumerate(rows, 1))
            with (self.subTest(actor=actor, campos=fields),
                  patch.object(actividad, "timeline", return_value=history)):
                final = actividad.feed("ficticio", len(rows))
                for cut in range(1, len(rows) + 1):
                    self.assertEqual(actividad.feed("ficticio", cut), final[:cut])
                self.assertEqual(final[2]["actor"], actor if visible else None)
                self.assertIsNone(final[6]["actor"])
                for secret in ("autor", "privada-", "texto privado", "137"):
                    self.assertNotIn(secret, repr(final[:-1]))
                readings = [(e["orden"], e["actor"], a["valor"]) for e in final
                            for a in e.get("apuntes", ()) if a["clase"] == "medida"]
                self.assertEqual(readings, ([(5, actor, 0)] if visible else []) + [(10, "autor", 6)])

    def test_reconexion_con_baja_de_otro_evento_de_la_misma_pregunta(self):
        from servidor.administracion import actividad

        task = dict(task_id="comun", task_version="t1", founder=True, role="round_proposal")
        first = dict(reservation_id="privada-1")
        second = dict(reservation_id="privada-2")
        for kind, actor in (("market.release", "Atlas"), ("market.expire", "sistema")):
            rows = [
                ("P1", "original", "market.reserve", "Atlas", dict(task, **first)),
                ("P2", "otra", "market.reserve", "Nara", dict(task, **second)),
                ("P2", "otra", kind, actor, first),
                ("P1", "reformulada", kind, actor, first),
                ("P1", "original", kind, actor, first),
                ("P2", "otra", "market.release", "Nara", second),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=movement, actor_id=author, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=event, event__question_id=question, data=data)
                for n, (question, event, movement, author, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1", "P2"):
                    with self.subTest(baja=kind, rama=branch):
                        known = actividad.feed("ficticio", 2, branch)
                        resumed = actividad.feed("ficticio", 4, branch)
                        final = actividad.feed("ficticio", 6, branch)
                        self.assertEqual(known, [e for e in resumed if e["orden"] <= 2])
                        self.assertEqual(resumed, [e for e in final if e["orden"] <= 4])
                        for event in final:
                            self.assertIsNone(event["actor"])
                            if event["orden"] in (3, 4):
                                self.assertNotIn("apuntes", event)
                        expected = [(5, "plaza-1")] if branch != "P2" else []
                        if branch != "P1":
                            expected.append((6, "plaza-2"))
                        self.assertEqual([(e["orden"], a["clave"]) for e in final
                                          for a in e.get("apuntes", ()) if a.get("retirar")], expected)
                        self.assertNotIn("privada-", repr(final))

    def test_plaza_previa_al_inicio_y_reconexion_tras_apertura(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="tarea", task_version="t1")
        rows = [
            ("market.publish", "sistema", dict(task, role="round_proposal")),
            ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas",
                                             reservation_id="reserva", session_id="sesion")),
            ("usage.founder", "Atlas", dict(entry=10)),
            ("round.start", "Atlas", {}),
            ("round.initial", "Atlas", dict(proposal="original privado")),
            ("round.initial", "Nara", dict(proposal="otro original")),
            ("round.reveal", "sistema", {}),
            ("usage.founder", "Atlas", dict(entry=11)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="version", event__question_id="P1", data=data, reason="")
            for n, (kind, actor, data) in enumerate(rows, 1))
        run = dict(reservation_id="reserva", session_id="sesion", run_id="llamada")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run, reserved_tokens=80, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run, tokens=0, micros=0, source="adapter")),
        ]

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", ledger)):
            recovered = actividad.feed(project, 8, "P1")
            previous = actividad.feed(project, 6, "P1")
            self.assertEqual(previous, recovered[:6])
            for private in ("Atlas", "Nara", "original privado", "otro original", "sesion"):
                self.assertNotIn(private, repr(previous))
            for cut, expected in [
                (2, (None, 1, 0, 0)), (3, (None, 0, 80, 0)), (6, (None, 0, 80, 0)),
                (7, ("Atlas", 0, 80, 0)), (8, ("Atlas", 0, 0, 1)),
            ]:
                with self.subTest(cut=cut):
                    panel = actividad.founder_activity(project, cut)
                    author, = panel["authors"]
                    self.assertEqual((author["actor"], author["unreported"], author["reserved"],
                                      author["measured_runs"]), expected)
                    self.assertEqual(author["measured"], 0)
                    self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                     [(7, "Atlas · Nara")] if cut >= 7 else [])

    def test_requisito_resuelto_desde_otra_rama_sin_hoja_operativa(self):
        from servidor.administracion.actividad import _founder_projection, _pending_by_question

        rows = [(1, "tree.requires", "sistema", 0, "P1", dict(target="P2", reason="Falta un dato"))]
        activity = dict(nodes={"P1": {}, "P2": {}}, blocked=[dict(question="P1", missing=["P2"])])
        before = _founder_projection(rows, bool, activity=activity)
        self.assertEqual(before["blocks"][0]["cause"], "Falta un dato")
        rows.append((2, "tree.decision", "Nara", 0, "P2", dict(decision="atomic")))
        activity["blocked"] = []
        after = _founder_projection(rows, bool, activity=activity)
        self.assertEqual(after["blocks"], [])
        self.assertEqual(_pending_by_question(activity)["P1"], ((), ()))
        self.assertEqual(after["milestones"][:1], before["milestones"])

    def test_reconexion_desde_reserva_sin_rol_antes_del_primer_original(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-ficticio")
        rows = [
            ("market.reserve", "Atlas", dict(founder=True, agent_id="Atlas", reservation_id="privada")),
            ("market.report", "Atlas", dict(reservation_id="privada", tokens=123)),
            ("round.initial", "Atlas", dict(proposal="original privado")),
            ("market.report", "Atlas", dict(tokens=123)),
            ("round.initial", "Nara", dict(proposal="original privado")),
            ("round.reveal", "sistema", {}),
            ("market.report", "Atlas", dict(reservation_id="privada", tokens=0, complete=True)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="version", event__question_id="P1", data=data, reason="")
            for n, (kind, actor, data) in enumerate(rows, 1))

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent.objects, "filter", return_value=Historial()),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
            recovered = actividad.feed(project, 7, "P1")
            for cut in range(1, 6):
                with self.subTest(cut=cut):
                    previous = actividad.feed(project, cut, "P1")
                    founders = actividad.founder_activity(project, cut)
                    self.assertEqual(previous, recovered[:cut])
                    self.assertIsNone(founders["authors"][0]["actor"])
                    for value in ("Atlas", "Nara", "privada", "original privado", "123"):
                        self.assertNotIn(value, repr((previous, founders)))
            opened = actividad.founder_activity(project, 7)
        self.assertEqual(opened["milestones"][0]["actor"], "Atlas · Nara")
        author, = opened["authors"]
        # El informe de mercado no liquida por sí mismo el fondo.
        self.assertEqual((author["actor"], author["measured_runs"], author["unreported"]), ("Atlas", 0, 1))
        self.assertEqual(recovered[-1]["apuntes"][0]["valor"], 0)

    def test_reinicio_no_abre_reservas_abandonadas_ni_admite_claves_repetidas(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        history = Historial()

        def add(kind, actor, **data):
            history.append(SimpleNamespace(sequence=len(history) + 1, kind=kind, actor_id=actor,
                                           occurred_at=datetime(2026, 1, 1, tzinfo=UTC), event_id="e",
                                           event__question_id="P1", data=data, reason=""))

        for actor, rid in (("Atlas", "anterior"), ("Nara", "vigente")):
            add("round.start", "sistema")
            add("market.reserve", actor, founder=True, agent_id=actor, reservation_id=rid)
            add("round.initial", actor)
        # La ronda nueva necesita un par independiente. El primer autor
        # abandonó la ronda anterior y no puede completar esta apertura.
        add("round.initial", "segunda-persona")
        add("round.reveal", "sistema")
        add("market.release", "Atlas", reservation_id="anterior")
        add("market.reserve", "externo", founder=False, agent_id="externo", reservation_id="vigente")

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent.objects, "filter", return_value=Historial()),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
            panel = actividad.founder_activity(project, 9)
            self.assertEqual([row["actor"] for row in panel["authors"]], ["Nara", None])
            self.assertEqual([row["actor"] for row in panel["milestones"]], ["Nara"])
            self.assertNotIn("Atlas", repr((panel, actividad.feed(project, 9))))
            with self.assertRaises(ValueError):
                actividad.founder_activity(project, 10)

    def test_reconexion_no_atribuye_informes_de_rondas_abandonadas(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        old = dict(task_id="propuestas", task_version="t1")
        for restart, version, prior in (("round.start", "t2", old), ("tree.revision", "t1", old),
                                        ("round.start", "t1", {})):
            current = dict(old, task_version=version)
            # Si se reutiliza la tarea, solo la plaza distingue el informe vigente.
            reference = current if version == "t2" else dict(current, reservation_id="vigente")
            rows = [
                ("round.start", "sistema", {}),
                ("market.reserve", "Atlas", dict(prior, founder=True, agent_id="Atlas",
                                                 role="round_proposal", reservation_id="anterior")),
                ("round.initial", "Atlas", {}),
                (restart, "sistema", {}),
                ("market.reserve", "Nara", dict(current, founder=True, agent_id="Nara",
                                                role="round_proposal", reservation_id="vigente")),
                ("round.initial", "Nara", {}),
                ("round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "Atlas", dict(old, tokens=137, complete=True)),
                ("market.release", "Atlas", {}),
                ("market.report", "Nara", dict(reference, tokens=0, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data, reason="")
                for n, (kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                return history.filter(sequence__lte=until)

            with (self.subTest(reinicio=restart, version=version), patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent.objects, "filter", return_value=Historial()),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                recovered = actividad.feed(project, len(rows), "P1")
                for cut in range(1, len(rows) + 1):
                    self.assertEqual(actividad.feed(project, cut, "P1"), recovered[:cut])
                self.assertNotIn("Atlas", repr(recovered))
                self.assertNotIn("apuntes", recovered[8])
                self.assertEqual(recovered[-1]["actor"], "Nara")
                self.assertEqual(recovered[-1]["apuntes"][0]["valor"], 0)
                panel = actividad.founder_activity(project, len(rows))
                self.assertEqual([m["actor"] for m in panel["milestones"]], ["Nara"])
                self.assertEqual([(a["actor"], a["unreported"]) for a in panel["authors"]],
                                 [("Nara", 1), (None, 1)])

    def test_consumo_de_originales_se_atribuye_al_abrir_su_ronda(self):
        from servidor.administracion import actividad
        from servidor.agentes import consumo
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-ficticio")
        history = Historial()

        def add(kind, actor, event="actual", **data):
            history.append(SimpleNamespace(sequence=len(history) + 1, kind=kind, actor_id=actor,
                                           occurred_at=datetime(2026, 1, 1, tzinfo=UTC), event_id=event,
                                           event__question_id="P1", data=data, reason="privado"))

        add("round.start", "sistema")
        for actor, rid in (("Atlas", "res-a"), ("Nara", "res-b")):
            add("market.reserve", actor, role="round_proposal", founder=True,
                reservation_id=rid, agent_id=actor)
            add("market.renew", actor, reservation_id=rid)
            add("usage.founder", actor, entry=len(history))
            add("round.initial", actor, proposal="privado")
            add("market.release", actor, reservation_id=rid)
        add("round.reveal", "sistema", event="otra-version")
        cut = len(history)
        add("round.reveal", "sistema")

        def readings(pk, events, leases):
            self.assertEqual(pk, project.pk)
            self.assertEqual({rid: row.actor_id for rid, row in leases.items()},
                             {"res-a": "Atlas", "res-b": "Nara"})
            return {"res-a": {"a": _obs("measured", 0)}, "res-b": {"b": _obs("unknown", reserved=75)}}

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(consumo, "runs_at_cut", readings)):
            sealed = actividad.founder_activity(project, cut)
            first = actividad.feed(project, cut)
            opened = actividad.founder_activity(project, cut + 1)
            recovered = actividad.feed(project, cut + 1)
            self.assertEqual(sealed, actividad.founder_activity(project, cut))

        for token in ("Atlas", "Nara", "res-a", "res-b", "privado"):
            self.assertNotIn(token, repr((sealed, first)))
        total, = sealed["authors"]
        self.assertEqual((total["actor"], total["runs"], total["reserved"]), (None, 2, 75))
        self.assertEqual(recovered[:len(first)], first)
        self.assertEqual([(m["number"], m["actor"]) for m in opened["milestones"]],
                         [(cut + 1, "Atlas · Nara")])
        self.assertEqual([(a["actor"], a["measured_runs"], a["reserved"]) for a in opened["authors"]],
                         [("Atlas", 1, 0), ("Nara", 0, 75)])

    def test_acuses_de_plaza_diferida_y_cambio_de_version(self):
        from servidor.administracion import actividad

        task = dict(task_id="ficticia", task_version="t1")
        events = [
            ("market.publish", "sistema", dict(task, visible_from=5)),
            ("market.reserve", "Atlas", dict(task, reservation_id="oculta")),
            ("usage.founder", "Atlas", dict(entry=10)),
            ("market.renew", "Atlas", dict(reservation_id="oculta")),
            ("tree.requires", "sistema", dict(target="P2")),
            ("market.report", "Atlas", dict(task, reservation_id="oculta", tokens=45)),
            ("tree.revision", "sistema", {}),
        ]
        history = Historial(SimpleNamespace(sequence=n, kind=kind, actor_id=actor,
                                            occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                                            event__question_id="P1", data=data)
                            for n, (kind, actor, data) in enumerate(events, 1))
        with patch.object(actividad, "timeline", return_value=history):
            before = actividad.feed("p", 5)
            after = actividad.feed("p", 7)
        self.assertEqual(after[:len(before)], before)
        self.assertEqual(before[-1]["bloqueo"], "P2")
        self.assertIsNone(after[-1]["bloqueo"])
        self.assertNotIn("Atlas", repr(after))
        self.assertFalse(any(e.get("apuntes") for e in after))

    def test_panel_denegado_antes_de_leer_el_proyecto(self):
        from django.core.exceptions import PermissionDenied
        from servidor.administracion import actividad

        request = SimpleNamespace(user=SimpleNamespace(is_active=True, is_superuser=False))
        with (patch.object(actividad, "require_administrator", side_effect=PermissionDenied) as permiso,
              patch.object(actividad, "founder_activity") as detalle,
              patch.object(actividad, "timeline") as historial,
              self.assertRaises(PermissionDenied)):
            actividad.board(request, SimpleNamespace(pk="ficticio"), {}, {}, [])
        permiso.assert_called_once_with(request.user)
        detalle.assert_not_called()
        historial.assert_not_called()

    def test_apertura_y_bloqueo_de_la_version_vigente(self):
        from servidor.administracion.actividad import _founder_projection

        owns = {"Atlas", "Nara"}.__contains__
        rows = [
            (1, "round.initial", "Atlas", 0, "P1", dict(event_id="anterior", proposal="privado")),
            (2, "tree.requires", "sistema", 0, "P1",
             dict(event_id="anterior", target="P2", reason="causa antigua")),
            (3, "round.initial", "Nara", 0, "P1", dict(event_id="actual", proposal="privado")),
            (4, "round.reveal", "sistema", 0, "P1", dict(event_id="actual")),
            (5, "tree.requires", "sistema", 0, "P1",
             dict(event_id="actual", target="P2", reason="Falta el dato")),
            (6, "tree.decision", "Nara", 0, "P1", dict(event_id="actual", decision="atomic")),
        ]
        activity = dict(nodes={"P1": {"event_id": "actual"}}, blocked=[dict(question="P1", missing=["P2"])])
        before = _founder_projection(rows[:3], owns, activity=activity)
        self.assertEqual(before["milestones"], [])
        self.assertNotIn("causa antigua", repr(before))
        opened = _founder_projection(rows, owns, activity=activity)
        self.assertEqual([(row["number"], row["actor"]) for row in opened["milestones"]],
                         [(4, "Nara"), (6, "Nara")])
        self.assertNotIn("privado", repr(opened))
        self.assertEqual(opened["blocks"], [dict(question="P1", target="P2", number=5, cause="Falta el dato")])
        self.assertEqual(opened["branches"][0]["state"], "blocked")
        activity["blocked"] = []
        resolved = _founder_projection(rows, owns, activity=activity)
        self.assertEqual(resolved["blocks"], [])
        self.assertEqual(resolved["branches"][0]["state"], "atomic")

    def test_varias_fases_de_una_reserva_y_contadores_invalidos(self):
        from servidor.administracion.actividad import _founder_totals

        leases = {"r": dict(founder=True, actor="Atlas")}
        runs = {"proponer": _obs("measured", 40), "criticar": _obs("measured", 0),
                "decidir": _obs("unknown", reserved=75)}
        author, = _founder_totals(leases, {"r": runs})
        self.assertEqual((author["measured"], author["measured_runs"], author["reserved"]), (40, 2, 75))
        self.assertEqual((author["runs"], author["pending_runs"]), (3, 1))
        for bad in (_obs("measured", False), _obs("measured", -1), _obs("unknown", reserved=True),
                    _obs("unknown", 0), _obs("estimated", 45)):
            with self.subTest(observation=bad), self.assertRaises(ValueError):
                _founder_totals(leases, {"r": {"intento": bad}})

    def test_consumo_por_autor_distingue_reservado_desconocido_y_cero(self):
        from servidor.administracion.actividad import _founder_totals
        reservations = {
            "r1": {"founder": True, "actor": "Atlas"},
            "r2": {"founder": True, "actor": "Nara"},
            "r3": {"founder": True, "actor": "Atlas"},
            "r4": {"founder": False, "actor": "externo"},
            "r5": {"founder": True, "actor": "Atlas"},
        }
        usage = {
            "r1": {"run1": _obs("measured", 0)},
            "r2": {"run2": _obs("measured", 500)},
            "r3": {"run3": _obs("unknown", None, 120)},
            "r4": {"run4": _obs("measured", 900)},
        }
        authors = {row["actor"]: row for row in _founder_totals(reservations, usage)}
        self.assertEqual(sorted(authors), ["Atlas", "Nara"])
        atlas = authors["Atlas"]
        self.assertEqual(atlas["measured"], 0)
        self.assertEqual(atlas["measured_runs"], 1)
        self.assertEqual(atlas["reserved"], 120)
        self.assertEqual(atlas["unknown_runs"], 2)
        self.assertEqual(atlas["pending_runs"], 1)
        self.assertEqual(atlas["unreported"], 1)
        self.assertEqual(atlas["runs"], 2)
        nara = authors["Nara"]
        self.assertEqual(nara["measured"], 500)
        self.assertEqual(nara["measured_runs"], 1)
        self.assertEqual(nara["unknown_runs"], 0)

    def test_hitos_bloqueo_y_ramas_por_corte(self):
        from servidor.administracion.actividad import _founder_projection
        owns = lambda actor: actor in {"Atlas", "Nara"}
        rows = [
            (1, "round.start", "Atlas", 0, None, {}),
            (2, "round.initial", "Atlas", 0, "P1", {}),
            (3, "round.initial", "Nara", 0, "P1", {}),
            (4, "round.reveal", "Atlas", 0, "P1", {}),
            (5, "tree.requires", "Nara", 0, "P1", {"target": "P2", "reason": "Falta evidencia"}),
            (6, "tree.decision", "Atlas", 0, "P1", {"decision": "atomic"}),
            (7, "tree.requires", "Nara", 0, "P2", {"target": "P3"}),
            (8, "project.pause", "Atlas", 0, None, {}),
        ]
        out = _founder_projection(rows, owns)
        self.assertEqual([m["number"] for m in out["milestones"]], [4, 5, 6, 7, 8])
        self.assertEqual(out["milestones"][0]["actor"], "Atlas · Nara")
        self.assertEqual(out["blocks"], [dict(question="P2", target="P3", cause=None, number=7)])
        self.assertEqual([(b["question"], b["state"], b["number"]) for b in out["branches"]],
                         [("P1", "atomic", 6), ("P2", "blocked", 7)])
        self.assertTrue(all(b["state_label"] for b in out["branches"]))

    def test_privacidad_antes_de_la_apertura(self):
        from servidor.administracion.actividad import _founder_projection
        owns = lambda actor: actor in {"Atlas", "Nara"}
        rows = [
            (1, "round.start", "Atlas", 0, None, {}),
            (2, "round.initial", "Atlas", 0, "P1", {"proposal": "texto privado"}),
            (3, "round.initial", "Nara", 0, "P1", {"proposal": "texto privado"}),
        ]
        out = _founder_projection(rows, owns)
        self.assertEqual(out["milestones"], [])
        self.assertEqual(out["blocks"], [])
        self.assertEqual([(b["question"], b["state"]) for b in out["branches"]], [("P1", "proposed")])
        self.assertNotIn("texto privado", repr(out))

    def test_reconexion_conserva_el_prefijo_por_corte(self):
        from servidor.administracion.actividad import _founder_projection
        owns = lambda actor: actor in {"Atlas", "Nara"}
        rows = [
            (4, "round.reveal", "Atlas", 0, "P1", {}),
            (5, "tree.requires", "Nara", 0, "P1", {"target": "P2", "reason": "Falta evidencia"}),
            (6, "tree.decision", "Atlas", 0, "P1", {"decision": "atomic"}),
            (7, "tree.requires", "Nara", 0, "P2", {"target": "P3"}),
            (8, "project.pause", "Atlas", 0, None, {}),
        ]
        previo = _founder_projection(rows[:2], owns)
        completo = _founder_projection(rows, owns)
        self.assertEqual(previo["blocks"][0]["cause"], "Falta evidencia")
        self.assertEqual(completo["milestones"][:len(previo["milestones"])], previo["milestones"])
        self.assertEqual([m["number"] for m in completo["milestones"]],
                         sorted(m["number"] for m in completo["milestones"]))
        self.assertEqual(completo["blocks"], [dict(question="P2", target="P3", cause=None, number=7)])

    def test_bloqueos_vigentes_en_dos_lenguas(self):
        from django.utils.translation import override
        from servidor.administracion.actividad import _founder_projection

        rows = [
            (1, "tree.decision", "Atlas", 0, "P1", {"decision": "atomic"}),
            (2, "tree.requires", "Nara", 0, "P1", {"target": "P2"}),
            (3, "tree.requires", "Nara", 0, "P1", {"target": "P3"}),
        ]
        leaf = dict(question="P1", missing=["P2"], pending=["A1"])
        activity = dict(nodes={"P1": {}, "P2": {}, "P3": {}}, blocked=[],
                        operational=dict(leaves=[leaf]))
        with override("en"):
            result = _founder_projection(rows, bool, activity=activity)
        self.assertEqual({row["target"]: row["cause"] for row in result["blocks"]},
                         {"P2": "Unmet requirement", "A1": "Pending help request"})
        branch = next(b for b in result["branches"] if b["question"] == "P1")
        self.assertEqual(branch["state_label"], "Blocked")
        self.assertEqual(branch["number"], 2)
        leaf.update(missing=[], pending=[])
        with override("es"):
            result = _founder_projection(rows, bool, activity=activity)
        self.assertEqual(result["blocks"], [])
        self.assertEqual({b["question"]: b["state_label"] for b in result["branches"]},
                         {"P1": "Atómica", "P2": "En espera", "P3": "En espera"})

    def test_panel_al_reconectar_con_liquidacion_tardia(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-ficticio")
        history = Historial()

        def add(kind, actor, **data):
            history.append(SimpleNamespace(sequence=len(history) + 1, kind=kind, actor_id=actor,
                                           occurred_at=datetime(2026, 1, 1, tzinfo=UTC), event_id="e",
                                           event__question_id="P1", data=data, reason="motivo privado"))

        add("market.reserve", "Atlas", reservation_id="r", session_id="s", agent_id="Atlas", founder=True)
        add("usage.founder", "Atlas", entry=10)
        add("round.initial", "Atlas", proposal="privado")
        add("round.initial", "Nara", proposal="privado")
        add("round.reveal", "sistema")
        add("usage.founder", "Atlas", entry=11)
        add("round.comment", "Nara", reason="privado")
        run = dict(reservation_id="r", session_id="s", run_id="intento")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run, reserved_tokens=190, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run, tokens=0, micros=0, source="adapter")),
        ]

        def timeline(pk, *, until=None):
            self.assertEqual(pk, project.pk)
            return history.filter(sequence__lte=until)

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", ledger)):
            before = actividad.founder_activity(project, 4)
            initial = actividad.feed(project, 4, "P1")
            after = actividad.founder_activity(project, 7)
            recovered = actividad.feed(project, 7, "P1")
            self.assertEqual(before, actividad.founder_activity(project, 4))
            history[0].data["agent_id"] = "Nara"
            with self.assertRaises(ValueError):
                actividad.founder_activity(project, 7)
        self.assertEqual(before["milestones"], [])
        self.assertEqual(before["authors"][0]["reserved"], 190)
        self.assertEqual(before["authors"][0]["measured_runs"], 0)
        self.assertIsNone(before["authors"][0]["actor"])
        self.assertEqual(before["authors"][0]["runs"], 1)
        self.assertEqual(before["authors"][0]["unknown_runs"], 1)
        self.assertEqual(before["authors"][0]["pending_runs"], 1)
        self.assertNotIn("Atlas", repr(before))
        self.assertEqual([e["actor"] for e in initial[-2:]], [None, None])
        self.assertTrue(all(e["actor"] is None for e in initial))
        self.assertNotIn("Atlas", repr(initial))
        self.assertEqual(recovered[:len(initial)], initial)
        self.assertTrue(all(e["actor"] is None for e in recovered[:len(initial)]))
        self.assertEqual(after["authors"][0]["actor"], "Atlas")
        self.assertNotIn("privado", repr((before, after, recovered)))
        self.assertEqual([(m["number"], m["actor"]) for m in after["milestones"]],
                         [(5, "Atlas · Nara"), (7, "Nara")])
        author, = after["authors"]
        self.assertEqual((author["reserved"], author["measured_runs"], author["measured"]), (0, 1, 0))
        self.assertEqual(author["runs"], 1)

    def test_apertura_por_atlas_con_original_unico_de_nara(self):
        from servidor.administracion.actividad import _founder_projection

        owns = {"Atlas", "Nara"}.__contains__
        rows = [
            (1, "round.start", "Atlas", 0, "P1", {}),
            (2, "round.initial", "Nara", 0, "P1", dict(event_id="e", proposal="privado")),
            (3, "round.reveal", "Atlas", 0, "P1", dict(event_id="e")),
        ]
        out = _founder_projection(rows, owns)
        reveal, = out["milestones"]
        self.assertEqual(reveal["number"], 3)
        self.assertEqual(reveal["actor"], "Nara")
        self.assertEqual(reveal["opener"], "Atlas")
        self.assertNotIn("privado", repr(out))
        solo_apertura = _founder_projection(rows[:1] + rows[2:], owns)
        self.assertEqual(solo_apertura["milestones"], [])

    def test_reserva_diferida_no_revela_autor_ni_consumo(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-diferido")
        history = Historial()
        task = dict(task_id="tarea-ficticia", task_version="t1")

        def add(kind, actor, **data):
            history.append(SimpleNamespace(sequence=len(history) + 1, kind=kind, actor_id=actor,
                                           occurred_at=datetime(2026, 1, 1, tzinfo=UTC), event_id="e",
                                           event__question_id="P1", data=data, reason="motivo privado"))

        # El papel declarado, no el aplazamiento, permite atribuir la plaza visible.
        add("market.publish", "sistema", role="review", visible_from=5, estimated_tokens=100, **task)
        add("market.reserve", "Atlas", reservation_id="r-oculta", session_id="s",
            agent_id="Atlas", founder=True, slot_id="plaza", **task)
        add("usage.founder", "Atlas", entry=10)
        add("usage.founder", "Atlas", entry=11)
        add("market.reserve", "Nara", reservation_id="r-visible", session_id="s",
            agent_id="Nara", founder=True, slot_id="plaza", **task)
        add("usage.founder", "Nara", entry=12)
        add("usage.founder", "Nara", entry=13)

        def timeline(pk, *, until=None):
            self.assertEqual(pk, project.pk)
            return history.filter(sequence__lte=until)

        run_oculta = dict(reservation_id="r-oculta", session_id="s", run_id="intento-oculto")
        run_visible = dict(reservation_id="r-visible", session_id="s", run_id="intento-visible")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run_oculta, reserved_tokens=190, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run_oculta, tokens=500, micros=0, source="adapter")),
            SimpleNamespace(pk=12, sequence=3, kind="start", actor_id="Nara",
                            data=dict(run_visible, reserved_tokens=70, reserved_micros=1)),
            SimpleNamespace(pk=13, sequence=4, kind="settle", actor_id="Nara",
                            data=dict(run_visible, tokens=0, micros=0, source="adapter")),
        ]

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", ledger)):
            before = actividad.founder_activity(project, 4)
            opening = actividad.founder_activity(project, 5)
            after = actividad.founder_activity(project, 7)
            feed_before = actividad.feed(project, 4, "P1")
            feed_after = actividad.feed(project, 7, "P1")

        self.assertEqual(before["authors"], [])
        self.assertNotIn("r-oculta", repr(before))
        self.assertEqual([row["actor"] for row in opening["authors"]], ["Nara"])
        self.assertEqual(opening["authors"][0]["unreported"], 1)
        self.assertEqual([row["actor"] for row in after["authors"]], ["Nara"])
        nara, = after["authors"]
        self.assertEqual((nara["measured"], nara["measured_runs"], nara["reserved"]), (0, 1, 0))
        self.assertNotIn("r-oculta", repr(after))
        self.assertNotIn(500, [row["measured"] for row in after["authors"]])
        plazas = lambda eventos: [a["clave"] for e in eventos for a in e.get("apuntes", [])
                                  if a["clase"] == "reserva"]
        self.assertEqual(plazas(feed_before), [])
        self.assertEqual(plazas(feed_after), ["plaza-5"])
        self.assertEqual(feed_after[:len(feed_before)], feed_before)

    def test_publicacion_sin_rol_sella_la_reserva_fundadora_hasta_la_apertura(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-ambiguo")
        history = Historial()
        task = dict(task_id="tarea-ambigua", task_version="t1")

        def add(kind, actor, **data):
            history.append(SimpleNamespace(sequence=len(history) + 1, kind=kind, actor_id=actor,
                                           occurred_at=datetime(2026, 1, 1, tzinfo=UTC), event_id="e",
                                           event__question_id="P1", data=data, reason="motivo privado"))

        # Convocatoria histórica sin papel ni planning_start: no acredita por sí
        # sola que la plaza fundadora pueda atribuirse en público.
        add("market.publish", "sistema", estimated_tokens=80, **task)
        add("market.reserve", "Atlas", reservation_id="reserva-ambigua", session_id="s",
            agent_id="Atlas", founder=True, slot_id="plaza", **task)
        add("usage.founder", "Atlas", entry=10)
        add("market.report", "Atlas", reservation_id="reserva-ambigua", tokens=123, **task)
        # El depósito llega sin round.start previo: la reserva ya estaba sellada.
        add("round.initial", "Atlas", proposal="original privado")
        add("round.initial", "Nara", proposal="original privado")
        add("usage.founder", "Atlas", entry=11)
        add("round.reveal", "sistema")
        add("market.report", "Atlas", reservation_id="reserva-ambigua", tokens=0, complete=True, **task)
        cut = len(history)

        def timeline(pk, *, until=None):
            self.assertEqual(pk, project.pk)
            return history.filter(sequence__lte=until)

        run = dict(reservation_id="reserva-ambigua", session_id="s", run_id="intento")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run, reserved_tokens=190, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run, tokens=0, micros=0, source="adapter")),
        ]

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", ledger)):
            recovered = actividad.feed(project, cut, "P1")
            # Todos los cortes anteriores a la apertura conjunta (#8).
            for n in range(1, cut - 1):
                with self.subTest(cut=n):
                    previous = actividad.feed(project, n, "P1")
                    panel = actividad.founder_activity(project, n)
                    self.assertEqual(previous, recovered[:n])
                    self.assertEqual(panel, actividad.founder_activity(project, n))
                    self.assertEqual(panel["milestones"], [])
                    self.assertEqual([row["actor"] for row in panel["authors"]],
                                     [None] if n >= 2 else [])
                    for token in ("Atlas", "Nara", "reserva-ambigua", "original privado", "123"):
                        self.assertNotIn(token, repr((previous, panel)))
                    if n >= 2:
                        row, = panel["authors"]
                        if n == 2:
                            # La plaza aún no tiene acuse: consumo desconocido, sin retención conocida.
                            self.assertEqual((row["runs"], row["unreported"], row["unknown_runs"],
                                              row["reserved"], row["measured_runs"]), (0, 1, 1, 0, 0))
                        elif n < 7:
                            self.assertEqual((row["runs"], row["unreported"], row["unknown_runs"],
                                              row["reserved"], row["measured_runs"]), (1, 0, 1, 190, 0))
                        else:
                            self.assertEqual((row["reserved"], row["measured_runs"], row["measured"]),
                                             (0, 1, 0))
            opened = actividad.founder_activity(project, cut)
        self.assertEqual([(m["number"], m["actor"]) for m in opened["milestones"]],
                         [(8, "Atlas · Nara")])
        self.assertEqual(opened["branches"][0]["state"], "revealed")
        author, = opened["authors"]
        self.assertEqual((author["actor"], author["measured"], author["measured_runs"], author["reserved"]),
                         ("Atlas", 0, 1, 0))
        self.assertEqual((author["runs"], author["pending_runs"], author["unreported"]), (1, 0, 0))
        # El cero medido se conserva y solo se hace público tras la apertura.
        self.assertEqual(recovered[-1]["actor"], "Atlas")
        self.assertEqual(recovered[-1]["apuntes"][0]["valor"], 0)
        self.assertTrue(recovered[-1]["apuntes"][0]["completa"])
        self.assertNotIn("original privado", repr((opened, recovered)))
        self.assertNotIn("motivo privado", repr((opened, recovered)))

    def test_reconexion_con_convocatoria_diferida_sin_rol_espera_la_apertura(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-diferido-sin-papel")
        task = dict(task_id="tarea-diferida", task_version="t1")
        rows = [
            ("market.publish", "sistema", dict(task, visible_from=2, estimated_tokens=80)),
            ("project.resume", "sistema", {}),
            # La convocatoria ya es visible, pero nada acredita un papel público.
            ("market.reserve", "Atlas", dict(task, reservation_id="reserva-diferida", session_id="s",
                                             agent_id="Atlas", founder=True, slot_id="plaza")),
            ("usage.founder", "Atlas", dict(entry=10)),
            ("market.report", "Atlas", dict(task, reservation_id="reserva-diferida", tokens=123)),
            ("round.initial", "Atlas", dict(proposal="original privado")),
            ("round.initial", "Nara", dict(proposal="original privado")),
            ("round.reveal", "sistema", {}),
            ("usage.founder", "Atlas", dict(entry=11)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e", event__question_id="P1", data=data, reason="")
            for n, (kind, actor, data) in enumerate(rows, 1))
        run = dict(reservation_id="reserva-diferida", session_id="s", run_id="intento")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run, reserved_tokens=190, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run, tokens=0, micros=0, source="adapter")),
        ]

        def timeline(pk, *, until=None):
            self.assertEqual(pk, project.pk)
            return history.filter(sequence__lte=until)

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        # autor, ejecuciones, sin informe, reservado y llamadas medidas
        expected = {1: [], 2: [], 3: [(None, 0, 1, 0, 0)], 8: [("Atlas", 1, 0, 190, 0)],
                    9: [("Atlas", 1, 0, 0, 1)]}
        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", ledger)):
            recovered = actividad.feed(project, 9, "P1")
            for cut in range(1, 10):
                with self.subTest(cut=cut):
                    previous = actividad.feed(project, cut, "P1")
                    panel = actividad.founder_activity(project, cut)
                    self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                    self.assertEqual([(a["actor"], a["runs"], a["unreported"], a["reserved"],
                                       a["measured_runs"]) for a in panel["authors"]],
                                     expected.get(cut, [(None, 1, 0, 190, 0)]))
                    self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                     [(8, "Atlas · Nara")] if cut >= 8 else [])
                    if cut < 8:
                        for token in ("Atlas", "Nara", "reserva-diferida", "original privado", "123"):
                            self.assertNotIn(token, repr((previous, panel)))

    def test_reconexion_oculta_informe_sin_plaza_de_reserva_anticipada(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-ficticio")
        task = dict(task_id="propuestas", task_version="t1")
        rows = [
            ("e", "market.publish", "sistema", dict(task, visible_from=3, estimated_tokens=80)),
            ("e", "market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas",
                                                  reservation_id="anticipada", session_id="s")),
            ("e", "project.resume", "sistema", {}),
            # La tarea ya es visible. Todavía no hay ronda ni plaza pública.
            ("e", "market.report", "Atlas", dict(task, tokens=137, complete=True)),
            ("e", "market.report", "Atlas", dict(tokens=137)),
            ("e", "market.release", "Atlas", task),
            ("e", "market.reserve", "Nara", dict(task, founder=True, agent_id="Nara",
                                                 reservation_id="vigente", session_id="s")),
            ("e", "round.initial", "Nara", dict(proposal="original privado")),
            ("e", "round.initial", "Atlas", dict(proposal="original privado")),
            ("e", "round.reveal", "sistema", {}),
            # Abrir la ronda no identifica la plaza del informe histórico.
            ("e", "market.report", "Atlas", dict(task, tokens=137, complete=True)),
            ("e", "market.report", "Nara", dict(task, reservation_id="vigente", tokens=0, complete=True)),
            ("e", "market.report", "externo", dict(task, task_version="t2", tokens=1)),
            ("e", "market.report", "externo", dict(task, task_id="otra", tokens=2)),
            ("otro", "market.report", "externo", dict(task, tokens=3)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id=event, event__question_id="P1", data=data, reason="")
            for n, (event, kind, actor, data) in enumerate(rows, 1))

        def timeline(pk, *, until=None):
            self.assertEqual(pk, project.pk)
            return history.filter(sequence__lte=until)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", return_value=Historial())):
            recovered = actividad.feed(project, len(rows), "P1")
            self.assertEqual([e["orden"] for e in recovered], list(range(3, len(rows) + 1)))
            for cut in range(1, len(rows) + 1):
                with self.subTest(cut=cut):
                    previous = actividad.feed(project, cut, "P1")
                    self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                    panel = actividad.founder_activity(project, cut)
                    if cut < 10:
                        for private in ("Atlas", "Nara", "anticipada", "original privado", "137"):
                            self.assertNotIn(private, repr((previous, panel)))
                    self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                     [(10, "Nara · Atlas")] if cut >= 10 else [])
                    self.assertEqual([(a["actor"], a["unreported"], a["measured_runs"])
                                      for a in panel["authors"]],
                                     [("Nara" if cut >= 10 else None, 1, 0)] if cut >= 7 else [])

        by_order = {e["orden"]: e for e in recovered}
        for n in (4, 5, 6, 11):
            self.assertIsNone(by_order[n]["actor"])
            self.assertNotIn("apuntes", by_order[n])
        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                         [(12, "Nara", 0), (13, "externo", 1), (14, "externo", 2), (15, "externo", 3)])

    def test_reconexion_sin_version_fiable_no_atribuye_informes_ni_hereda_papel(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-ficticio")
        task = dict(task_id="tarea", task_version="t1")
        for version, published, reserved in (
            ("", "", ""), ("  ", "  ", "  "), (True, 1, True), (1.0, 1, 1.0),
            (True, True, 1), (1.0, 1.0, 1),
        ):
            incomplete = dict(task, task_version=version)
            rows = [
                ("market.publish", "sistema", dict(task, visible_from=3)),
                ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas",
                                                 reservation_id="anticipada")),
                ("project.resume", "sistema", {}),
                ("market.report", "Atlas", dict(incomplete, tokens=137)),
                # Una versión distinta bien identificada conserva su lectura.
                ("market.report", "externo", dict(task, task_version="t2", tokens=0, complete=True)),
                ("market.publish", "sistema", dict(task, task_version=published, role="review")),
                ("market.reserve", "Nara", dict(task, task_version=reserved, founder=True,
                                                agent_id="Nara", reservation_id="vigente")),
                ("round.initial", "Nara", {}),
                ("round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "Atlas", dict(incomplete, tokens=137)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data, reason="")
                for n, (kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                return history.filter(sequence__lte=until)

            with (self.subTest(publicada=published, reservada=reserved),
                  patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                  patch.object(FounderEvent.objects, "filter", return_value=Historial())):
                recovered = actividad.feed(project, len(rows), "P1")
                for cut in range(1, len(rows) + 1):
                    previous = actividad.feed(project, cut, "P1")
                    self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                    panel = actividad.founder_activity(project, cut)
                    self.assertEqual([a["actor"] for a in panel["authors"]],
                                     [] if cut < 7 else [None] if cut < 10 else ["Nara"])
                    self.assertNotIn("Atlas", repr((previous, panel)))
                    if cut < 10:
                        self.assertNotIn("Nara", repr((previous, panel)))
                self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                  for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                 [(5, "externo", 0)])

    def test_reconexion_con_informes_generales_sin_evento_ni_plaza(self):
        from servidor.administracion import actividad

        early = dict(task_id="tarea", task_version="t1")
        current = dict(early, task_version="t2")
        rows = [
            ("e1", "market.publish", "sistema", dict(early, visible_from=3)),
            ("e1", "market.reserve", "Atlas", dict(early, founder=True, agent_id="Atlas",
                                                   reservation_id="anticipada")),
            ("e1", "project.resume", "sistema", {}),
            (None, "market.report", "Atlas", dict(early, tokens=137)),
            ("e2", "market.reserve", "Nara", dict(current, founder=True, agent_id="Nara",
                                                  reservation_id="pendiente")),
            (None, "market.report", "Nara", dict(current, tokens=241)),
            (None, "market.report", "externo", dict(early, task_version="t3", tokens=1)),
            ("e2", "round.initial", "Nara", {}),
            ("e2", "round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
            ("e2", "round.reveal", "sistema", {}),
            (None, "market.report", "Nara", dict(current, tokens=0, complete=True)),
            (None, "market.report", "Atlas", dict(early, tokens=137)),
            (None, "market.release", "Atlas", {}),
            ("e2", "market.report", "externo", dict(early, tokens=2)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id=event, event__question_id={"e1": "P1", "e2": "P2"}.get(event), data=data)
            for n, (event, kind, actor, data) in enumerate(rows, 1))

        with patch.object(actividad, "timeline", return_value=history):
            for branch in (None, "P1", "P2"):
                with self.subTest(rama=branch):
                    recovered = actividad.feed("ficticio", len(rows), branch)
                    for cut in range(1, len(rows) + 1):
                        self.assertEqual(actividad.feed("ficticio", cut, branch),
                                         [e for e in recovered if e["orden"] <= cut])
                    by_order = {e["orden"]: e for e in recovered}
                    for n in (4, 6, 12, 13):
                        self.assertIsNone(by_order[n]["actor"])
                        self.assertNotIn("apuntes", by_order[n])
                    expected = [(7, "externo", 1), (11, "Nara", 0)]
                    if branch != "P1":
                        expected.append((14, "externo", 2))
                    self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                      for a in e.get("apuntes", ()) if a["clase"] == "medida"], expected)

    def test_reconexion_sin_tarea_antes_de_la_primera_plaza_de_propuestas(self):
        from servidor.administracion import actividad

        task = dict(task_id="tarea", task_version="t1", role="round_proposal")
        other = dict(reservation_id="privada")
        rows = [
            ("e1", "market.publish", "sistema", task),
            (None, "market.report", "Atlas", dict(tokens=137)),
            (None, "market.reserve", "otro", dict(other, task_id="tarea", task_version="t2", founder=False)),
            (None, "market.report", "Atlas", dict(other, tokens=137)),
            (None, "market.report", "otro", dict(other, tokens=0, complete=True)),
            ("e1", "round.reveal", "sistema", {}),
            (None, "market.report", "Atlas", dict(task_id="tarea", task_version="t1", tokens=7)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id=event, event__question_id="P1" if event else None, data=data)
            for n, (event, kind, actor, data) in enumerate(rows, 1))
        with patch.object(actividad, "timeline", return_value=history):
            recovered = actividad.feed("ficticio", len(rows), "P1")
            for cut in range(1, len(rows) + 1):
                self.assertEqual(actividad.feed("ficticio", cut, "P1"), recovered[:cut])
            self.assertNotIn("Atlas", repr(recovered[:-1]))
            self.assertNotIn("privada", repr(recovered))
            self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                              for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                             [(5, "otro", 0), (7, "Atlas", 7)])

    def test_reconexion_con_informe_general_cuando_solo_el_deposito_identifica_la_tarea(self):
        from servidor.administracion import actividad

        task = dict(task_id="tarea", task_version="t1")
        for restart in (False, True):
            rows = [
                ("e1", "round.initial", "Atlas", dict(task, proposal="original privado")),
                (None, "market.report", "Atlas", dict(task, tokens=137)),
                (None, "market.report", "otro", dict(task, task_version="t2", tokens=4)),
                ("e2", "round.reveal", "sistema", {}),
                (None, "market.report", "Atlas", dict(task, tokens=137)),
                ("e1", "round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                ("e1", "round.start" if restart else "project.resume", "sistema", {}),
                ("e1", "round.reveal", "sistema", {}),
                (None, "market.report", "Atlas", dict(task, tokens=0, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=event, event__question_id={"e1": "P1", "e2": "P2"}.get(event), data=data)
                for n, (event, kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1", "P2"):
                    with self.subTest(reinicio=restart, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            previous = actividad.feed("ficticio", cut, branch)
                            self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                            if restart or cut < 9:
                                self.assertNotIn("Atlas", repr(previous))
                        for private in ("137", "original privado"):
                            self.assertNotIn(private, repr(recovered))
                        expected = [(3, "otro", 4)]
                        if not restart:
                            expected.append((9, "Atlas", 0))
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"], expected)

    def test_reconexion_sin_evento_no_anticipa_una_convocatoria_aplazada(self):
        from servidor.administracion import actividad

        task = dict(task_id="tarea", task_version="t1")
        questions = {"e1": "P1", "e2": "P2"}
        # El evento puede faltar en el informe o en la convocatoria.
        for call, origin in (("e1", None), (None, "e1")):
            for role in ({}, dict(role="review")):
                rows = [
                    # La misma tarea ya es visible en otra rama. No descarta el aplazamiento.
                    ("e2", "market.publish", "sistema", task),
                    (call, "market.publish", "sistema", dict(task, visible_from=8, **role)),
                    # Sin reserva anticipada ni papel de propuesta.
                    (origin, "market.report", "Atlas", dict(task, tokens=137, complete=True)),
                    (origin, "market.report", "Atlas", dict(task, task_version="", tokens=137)),
                    (origin, "market.release", "Atlas", task),
                    # Otra versión identificada conserva su lectura.
                    (origin, "market.report", "externo", dict(task, task_version="t2", tokens=1)),
                    # Con evento propio solo le afecta una convocatoria general.
                    ("e2", "market.report", "externo", dict(task, tokens=2)),
                    ("e1", "project.resume", "sistema", {}),
                    (origin, "market.report", "Atlas", dict(task, tokens=0, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id=event, event__question_id=questions.get(event), data=data)
                    for n, (event, kind, actor, data) in enumerate(rows, 1))
                readings = [(6, "externo", 1), (7, "externo", 2), (9, "Atlas", 0)]
                if call is None:
                    readings.pop(1)
                with patch.object(actividad, "timeline", return_value=history):
                    for branch in (None, "P1", "P2"):
                        with self.subTest(convocatoria=call, informe=origin, papel=role, rama=branch):
                            recovered = actividad.feed("ficticio", len(rows), branch)
                            for cut in range(1, len(rows) + 1):
                                previous = actividad.feed("ficticio", cut, branch)
                                self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                                if cut < 9:
                                    self.assertNotIn("Atlas", repr(previous))
                            self.assertNotIn("137", repr(recovered))
                            self.assertTrue({2, 3, 4, 5}.isdisjoint(e["orden"] for e in recovered))
                            expected = [row for row in readings if branch is None
                                        or questions.get(rows[row[0] - 1][0]) in (None, branch)]
                            self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                              for a in e.get("apuntes", ()) if a["clase"] == "medida"], expected)

    def test_reconexion_al_republicar_una_version_aun_aplazada(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="tarea", task_version="t1")
        lease = dict(reservation_id="privada")
        rows = [
            ("e1", "market.reserve", "externo", dict(task, founder=False, role="review", **lease)),
            ("e1", "market.publish", "sistema", dict(task, visible_from=9, estimated_tokens=80)),
            ("e1", "market.publish", "sistema", dict(task, visible_from=4, estimated_tokens=90)),
            (None, "market.report", "Atlas", dict(task, tokens=137)),
            ("e1", "market.report", "externo", dict(task, task_version="", tokens=137, **lease)),
            ("e1", "market.reserve", "Atlas", dict(task, role="review", founder=True,
                                                   agent_id="Atlas", reservation_id="anticipada")),
            (None, "market.report", "otro", dict(task, task_version="t2", tokens=2)),
            ("e2", "market.report", "otro", dict(task, tokens=3)),
            ("e1", "project.resume", "sistema", {}),
            ("e1", "market.report", "externo", dict(lease, tokens=0, complete=True)),
            ("e1", "market.reserve", "Nara", dict(task, role="review", founder=True,
                                                  agent_id="Nara", reservation_id="vigente")),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id=event, event__question_id={"e1": "P1", "e2": "P2"}.get(event), data=data)
            for n, (event, kind, actor, data) in enumerate(rows, 1))

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
            for cut in range(1, len(rows) + 1):
                authors = actividad.founder_activity(project, cut)["authors"]
                self.assertEqual([a["actor"] for a in authors], ["Nara"] if cut == 11 else [])
            for branch, orders in ((None, [1, 7, 8, 9, 10, 11]), ("P1", [1, 7, 9, 10, 11]), ("P2", [7, 8])):
                with self.subTest(rama=branch):
                    recovered = actividad.feed(project, len(rows), branch)
                    self.assertEqual([e["orden"] for e in recovered], orders)
                    for cut in range(1, len(rows) + 1):
                        self.assertEqual(actividad.feed(project, cut, branch),
                                         [e for e in recovered if e["orden"] <= cut])
                    for private in ("Atlas", "137", "privada"):
                        self.assertNotIn(private, repr(recovered))
                    readings = [(e["orden"], e["actor"], a["valor"], a["completa"]) for e in recovered
                                for a in e.get("apuntes", ()) if a["clase"] == "medida"]
                    expected = [(7, "otro", 2, False), (8, "otro", 3, False), (10, "externo", 0, True)]
                    self.assertEqual(readings, [r for r in expected if r[0] in orders])
                    if branch != "P2":
                        self.assertEqual([a["valor"] for e in recovered if e["orden"] == 9
                                          for a in e["apuntes"]], [80, 90])

    def test_plaza_fundadora_sin_evento_respeta_el_aplazamiento_de_otra_rama(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="tarea", task_version="t1", role="review")
        rows = [
            ("e1", "market.publish", "sistema", dict(task, visible_from=3)),
            (None, "market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas",
                                                   reservation_id="anticipada")),
            ("e1", "project.resume", "sistema", {}),
            (None, "market.reserve", "Nara", dict(task, founder=True, agent_id="Nara",
                                                  reservation_id="vigente")),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id=event, event__question_id="P1" if event else None, data=data, reason="")
            for n, (event, kind, actor, data) in enumerate(rows, 1))

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
            recovered = actividad.feed(project, 4)
            self.assertEqual([(e["orden"], e["actor"]) for e in recovered], [(3, "sistema"), (4, "Nara")])
            for cut in range(1, 5):
                with self.subTest(corte=cut):
                    self.assertEqual(actividad.feed(project, cut), [e for e in recovered if e["orden"] <= cut])
                    panel = actividad.founder_activity(project, cut)
                    self.assertEqual([(a["actor"], a["unreported"]) for a in panel["authors"]],
                                     [("Nara", 1)] if cut == 4 else [])
                    self.assertNotIn("Atlas", repr(panel))

    def test_reconexion_sella_plaza_externa_compatible_con_propuestas_de_otro_ambito(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        other = dict(task, task_version="t2")
        lease = dict(reservation_id="privada")
        slots = (task, dict(task, role="review"), dict(task_id="propuestas"),
                 dict(task, task_version=""), {})
        # El evento puede faltar en la plaza o en la convocatoria.
        for call, origin in (("e1", None), (None, "e1")):
            for slot in slots:
                rows = [
                    (call, "market.publish", "sistema", dict(task, role="round_proposal")),
                    # Otra versión identificada conserva autor y medición.
                    (origin, "market.reserve", "otro", dict(other, founder=False, reservation_id="ajena")),
                    (origin, "market.report", "otro", dict(other, reservation_id="ajena", tokens=0, complete=True)),
                    (origin, "market.reserve", "externo", dict(slot, founder=False, **lease)),
                    (origin, "market.report", "otro", dict(other, reservation_id="ajena", tokens=4)),
                    # El informe puede omitir la tarea, repetirla o no citar la plaza.
                    (origin, "market.report", "externo", dict(lease, tokens=137, complete=True)),
                    (origin, "market.report", "externo", dict(slot, tokens=137, **lease)),
                    (origin, "market.report", "externo", dict(tokens=137)),
                    ("e1", "round.start", "sistema", {}),
                    ("e1", "round.initial", "externo", dict(proposal="original privado")),
                    (origin, "market.report", "externo", dict(lease, tokens=137)),
                    ("e1", "round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                    ("e1", "round.reveal", "sistema", {}),
                    (origin, "market.report", "externo", dict(lease, tokens=7, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id=event, event__question_id="P1" if event else None, data=data)
                    for n, (event, kind, actor, data) in enumerate(rows, 1))
                expected = [(3, "otro", 0)]
                if origin is None:
                    if slot.get("task_version"):
                        expected.append((5, "otro", 4))
                else:
                    # Solo la apertura de su propio evento acredita la plaza.
                    expected.append((14, "externo", 7))
                with patch.object(actividad, "timeline", return_value=history):
                    for branch in (None, "P1"):
                        with self.subTest(convocatoria=call, plaza=origin, tarea=slot, rama=branch):
                            recovered = actividad.feed("ficticio", len(rows), branch)
                            for cut in range(1, len(rows) + 1):
                                self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                            self.assertEqual(recovered[1]["actor"], "otro")
                            self.assertNotIn("externo", repr(recovered[:-1]))
                            for private in ("137", "privada", "original privado"):
                                self.assertNotIn(private, repr(recovered))
                            self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                              for a in e.get("apuntes", ()) if a["clase"] == "medida"], expected)
                            if origin is None:
                                self.assertIsNone(recovered[-1]["actor"])

    def test_reconexion_papel_publico_no_abre_convocatoria_con_version_incompleta(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        partial = dict(task_id="propuestas")
        blank = dict(partial, task_version="")
        task = dict(partial, task_version="t1")
        private = dict(reservation_id="plaza-privada")
        public = dict(reservation_id="plaza-publica")
        founder = dict(founder=True, role="review", session_id="s")
        run = dict(private, session_id="s", run_id="llamada")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run, reserved_tokens=190, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run, tokens=0, micros=0, source="adapter")),
        ]

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        # La versión puede faltar en la convocatoria o en la plaza, y el evento también.
        for published, slot in ((partial, task), (blank, task), (task, partial), (task, blank), (partial, partial)):
            for call, origin in ((None, "e1"), ("e1", None)):
                rows = [
                    (call, "market.publish", "sistema", dict(published, role="round_proposal")),
                    # Una revisión independiente conserva su autor y el cero medido.
                    (origin, "market.reserve", "Nara", dict(founder, task_id="revision", task_version="t1",
                                                            agent_id="Nara", **public)),
                    (origin, "market.report", "Nara", dict(public, tokens=0, complete=True)),
                    (origin, "market.reserve", "Atlas", dict(slot, agent_id="Atlas", **founder, **private)),
                    (origin, "usage.founder", "Atlas", dict(entry=10)),
                    # Solo la plaza permite identificar la tarea del informe.
                    (origin, "market.report", "Atlas", dict(private, tokens=137, complete=True)),
                    ("e1", "round.start", "sistema", {}),
                    ("e1", "round.initial", "Atlas", dict(task, proposal="original privado")),
                    (origin, "usage.founder", "Atlas", dict(entry=11)),
                    (origin, "market.report", "Atlas", dict(private, tokens=137)),
                    ("e1", "round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                    ("e1", "round.reveal", "sistema", {}),
                    (origin, "market.report", "Atlas", dict(private, tokens=7, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id=event, event__question_id="P1" if event else None, data=data, reason="")
                    for n, (event, kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    return history.filter(sequence__lte=until)

                with (patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                      patch.object(FounderEvent.objects, "filter", ledger)):
                    for branch in (None, "P1"):
                        with self.subTest(convocatoria=(call, published), plaza=(origin, slot), rama=branch):
                            recovered = actividad.feed(project, len(rows), branch)
                            self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                            for cut in range(1, len(rows) + 1):
                                self.assertEqual(actividad.feed(project, cut, branch), recovered[:cut])
                            self.assertEqual(recovered[1]["actor"], "Nara")
                            self.assertNotIn("Atlas", repr(recovered[:12]))
                            for secret in ("137", "plaza-privada", "original privado"):
                                self.assertNotIn(secret, repr(recovered))
                            # La apertura de e1 no acredita la procedencia de una plaza general.
                            opened = [(13, "Atlas", 7)] if origin else []
                            self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                              for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                             [(3, "Nara", 0), *opened])
                            self.assertEqual(recovered[-1]["actor"], "Atlas" if origin else None)
                    for cut in range(1, len(rows) + 1):
                        with self.subTest(convocatoria=(call, published), plaza=(origin, slot), corte=cut):
                            panel = actividad.founder_activity(project, cut)
                            # autor, sin informe, reservado y llamadas medidas
                            expected = [("Nara", 1, 0, 0)] if cut >= 2 else []
                            if cut >= 4:
                                usage = (1, 0, 0) if cut == 4 else (0, 190, 0) if cut < 9 else (0, 0, 1)
                                if origin and cut >= 12:
                                    expected.insert(0, ("Atlas", *usage))
                                else:
                                    expected.append((None, *usage))
                            self.assertEqual([(a["actor"], a["unreported"], a["reserved"], a["measured_runs"])
                                              for a in panel["authors"]], expected)
                            self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                             [(12, "Atlas")] if cut >= 12 else [])
                            if cut < 12:
                                self.assertNotIn("Atlas", repr(panel))

    def test_reconexion_revision_fundadora_con_version_parcial_en_el_mismo_ambito(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        partial = dict(task_id="propuestas")
        full = dict(partial, task_version="t1")
        private = dict(reservation_id="plaza-privada")
        public = dict(reservation_id="plaza-publica")
        for event in ("e1", None):
            for call, slot in ((partial, full), (full, partial), (partial, partial)):
                rows = [
                    ("e1", "round.reveal", "sistema", {}),
                    (event, "market.publish", "sistema", dict(call, role="round_proposal")),
                    (event, "market.reserve", "Atlas", dict(slot, role="review", founder=True,
                                                          agent_id="Atlas", **private)),
                    (event, "market.report", "Atlas", dict(private, tokens=137, complete=True)),
                    (event, "market.reserve", "Nara", dict(public, task_id="otra", task_version="t1",
                                                          role="review", founder=True, agent_id="Nara")),
                    (event, "market.report", "Nara", dict(public, tokens=0, complete=True)),
                    ("e1", "round.start", "sistema", {}),
                    ("e1", "round.initial", "Atlas", dict(full, proposal="original privado")),
                    ("e1", "round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                    ("e1", "round.reveal", "sistema", {}),
                    (event, "market.report", "Atlas", dict(private, tokens=7, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id=origin, event__question_id="P1" if origin else None, data=data, reason="")
                    for n, (origin, kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    return history.filter(sequence__lte=until)

                with (self.subTest(evento=event, convocatoria=call, plaza=slot),
                      patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                    recovered = actividad.feed(project, len(rows), "P1")
                    for cut in range(1, len(rows) + 1):
                        previous = actividad.feed(project, cut, "P1")
                        self.assertEqual(previous, recovered[:cut])
                        panel = actividad.founder_activity(project, cut)
                        expected = ["Nara"] if cut >= 5 else []
                        if cut >= 3:
                            if event and cut >= 10:
                                expected.insert(0, "Atlas")
                            else:
                                expected.append(None)
                        self.assertEqual([a["actor"] for a in panel["authors"]], expected)
                        if cut < 10:
                            self.assertNotIn("Atlas", repr((panel, previous)))
                    for secret in ("137", "plaza-privada", "original privado"):
                        self.assertNotIn(secret, repr(recovered))
                    # La apertura de e1 no acredita una plaza general.
                    self.assertEqual(recovered[-1]["actor"], "Atlas" if event else None)
                    self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                      for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                     [(6, "Nara", 0), (11, "Atlas", 7)] if event else [(6, "Nara", 0)])

    def test_reconexion_republicacion_parcial_aplazada_mas_alla_de_la_apertura(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        partial = dict(task_id="propuestas")
        slot = dict(partial, task_version="t1", founder=True, agent_id="Atlas", reservation_id="privada")
        for role in (dict(role="review"), dict(phase="criticar"), dict(phase="decidir")):
            rows = [
                ("market.publish", "sistema", dict(partial, role="round_proposal")),
                ("market.publish", "sistema", dict(partial, visible_from=5)),
                ("round.reveal", "sistema", {}),
                ("market.reserve", "Nara", dict(phase="criticar", founder=True, agent_id="Nara",
                                                 reservation_id="independiente")),
                ("market.report", "Nara", dict(reservation_id="independiente", tokens=0, complete=True)),
                ("market.reserve", "Atlas", dict(slot, **role)),
                ("market.report", "Atlas", dict(reservation_id="privada", tokens=137)),
                ("round.start", "sistema", {}),
                ("round.initial", "Atlas", dict(proposal="original privado")),
                ("round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "Atlas", dict(reservation_id="privada", tokens=7, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e1", event__question_id="P1", data=data, reason="")
                for n, (kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                return history.filter(sequence__lte=until)

            with (self.subTest(papel=role), patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                recovered = actividad.feed(project, len(rows))
                self.assertEqual([e["orden"] for e in recovered], [1, *range(3, 13)])
                for cut in range(1, len(rows) + 1):
                    previous = actividad.feed(project, cut)
                    self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                    panel = actividad.founder_activity(project, cut)
                    if cut < 11:
                        self.assertNotIn("Atlas", repr((previous, panel)))
                    if cut >= 6:
                        self.assertEqual([a["actor"] for a in panel["authors"]],
                                         ["Nara", None] if cut < 11 else ["Atlas", "Nara"])
                self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                  for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                 [(5, "Nara", 0), (12, "Atlas", 7)])

    def test_reconexion_con_convocatoria_sin_identificador_y_plaza_con_version(self):
        from servidor.administracion import actividad

        task =dict(task_id="propuestas", task_version="t1")
        lease = dict(reservation_id="privada")
        for call, origin in (("e1", None), (None, "e1"), ("e1", "e1")):
            rows = [
                (call, "market.publish", "sistema", dict(role="round_proposal")),
                (origin, "market.report", "externo", dict(task, tokens=137)),
                (origin, "market.reserve", "externo", dict(task, founder=False, **lease)),
                (origin, "market.report", "externo", dict(lease, tokens=137, complete=True)),
                (origin, "market.reserve", "revisor", dict(task, founder=False, role="review",
                                                          reservation_id="revision")),
                (origin, "market.report", "revisor", dict(reservation_id="revision", tokens=0, complete=True)),
                ("e1", "round.start", "sistema", {}),
                ("e1", "round.initial", "externo", dict(task, proposal="original privado")),
                (origin, "market.report", "externo", dict(lease, tokens=137)),
                ("e1", "round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                ("e1", "round.reveal", "sistema", {}),
                (origin, "market.report", "externo", dict(lease, tokens=7, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=event, event__question_id="P1" if event else None, data=data)
                for n, (event, kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1", "P2"):
                    with self.subTest(convocatoria=call, plaza=origin, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed("ficticio", cut, branch),
                                             [e for e in recovered if e["orden"] <= cut])
                        for private in ("137", "privada", "original privado"):
                            self.assertNotIn(private, repr(recovered))
                        actors = {e["orden"]: e["actor"] for e in recovered}
                        expected = []
                        if origin is None or branch != "P2":
                            for n in (2, 3, 4, 9):
                                self.assertIsNone(actors[n])
                            self.assertEqual(actors[5], "revisor")
                            expected.append((6, "revisor", 0))
                            # Solo la plaza de e1 puede acogerse a su apertura.
                            if origin == "e1":
                                expected.append((12, "externo", 7))
                            else:
                                self.assertIsNone(actors[12])
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"], expected)

    def test_reconexion_sin_evento_durante_ronda_sin_tarea_identificada(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        lease = dict(reservation_id="privada")
        review = dict(reservation_id="revision")
        questions = {"e1": "P1", "e2": "P2"}
        for start in ("round.start", "round.initial"):
            rows = [
                ("e1", start, "sistema", {}),
                (None, "market.report", "externo", dict(task, tokens=137)),
                # Dos ramas identificadas se distinguen aun con la misma tarea.
                ("e2", "market.reserve", "otro", dict(task, founder=False, reservation_id="otra")),
                ("e2", "market.report", "otro", dict(reservation_id="otra", tokens=3)),
                (None, "market.reserve", "externo", dict(task, founder=False, **lease)),
                (None, "market.report", "externo", dict(lease, tokens=137, complete=True)),
                # La revisión acreditada conserva su autor y el cero medido.
                (None, "market.reserve", "revisor", dict(task, founder=False, role="review", **review)),
                (None, "market.report", "revisor", dict(review, tokens=0, complete=True)),
                ("e2", "round.reveal", "sistema", {}),
                (None, "market.renew", "externo", lease),
                ("e1", "round.initial", "externo", dict(task, proposal="original privado")),
                (None, "market.report", "externo", dict(lease, tokens=137)),
                ("e1", "round.reveal", "sistema", {}),
                # La apertura de e1 no acredita la procedencia de una plaza general.
                (None, "market.report", "externo", dict(lease, tokens=137)),
                (None, "market.release", "externo", lease),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=event, event__question_id=questions.get(event), data=data)
                for n, (event, kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1", "P2"):
                    with self.subTest(inicio=start, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed("ficticio", cut, branch),
                                             [e for e in recovered if e["orden"] <= cut])
                        by_order = {e["orden"]: e for e in recovered}
                        for n in (2, 5, 6, 10, 12, 14, 15):
                            self.assertIsNone(by_order[n]["actor"])
                        for private in ("externo", "privada", "original privado", "137"):
                            self.assertNotIn(private, repr(recovered))
                        self.assertEqual(by_order[7]["actor"], "revisor")
                        expected = [(8, "revisor", 0)]
                        if branch != "P1":
                            self.assertEqual(by_order[3]["actor"], "otro")
                            expected.insert(0, (4, "otro", 3))
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"], expected)

    def test_reconexion_fase_posterior_no_abre_convocatoria_general(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        partial = dict(task_id="propuestas")
        task = dict(partial, task_version="t1")
        other = dict(partial, task_version="t2")
        private = dict(reservation_id="plaza-privada")
        public = dict(reservation_id="plaza-publica")
        # Convocatoria, tarea de la plaza privada y tarea de la fase independiente.
        cases = ((task, task, {}), (task, task, other), (partial, task, {}), (task, partial, other))
        for phase in ("criticar", "decidir"):
            for call, slot, independent in cases:
                rows = [
                    ("e1", "round.start", "sistema", {}),
                    ("e1", "round.reveal", "sistema", {}),
                    (None, "market.publish", "sistema", dict(call, role="round_proposal")),
                    # Una fase independiente de la ronda abierta conserva el cero medido.
                    ("e1", "market.reserve", "Nara", dict(independent, founder=True, agent_id="Nara",
                                                          phase=phase, **public)),
                    ("e1", "market.report", "Nara", dict(public, tokens=0, complete=True)),
                    ("e1", "market.reserve", "Atlas", dict(slot, founder=True, agent_id="Atlas",
                                                           phase=phase, **private)),
                    # Solo la plaza permite identificar la tarea del informe.
                    ("e1", "market.report", "Atlas", dict(private, tokens=137, complete=True)),
                    ("e1", "round.start", "sistema", {}),
                    ("e1", "round.initial", "Atlas", dict(task, proposal="original privado")),
                    ("e1", "market.report", "Atlas", dict(private, tokens=137)),
                    ("e1", "round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                    ("e1", "round.reveal", "sistema", {}),
                    ("e1", "market.report", "Atlas", dict(private, tokens=7, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id=event, event__question_id="P1" if event else None, data=data, reason="")
                    for n, (event, kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    return history.filter(sequence__lte=until)

                with (patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                    for branch in (None, "P1"):
                        with self.subTest(fase=phase, convocatoria=call, plaza=slot, rama=branch,
                                          independiente=independent):
                            recovered = actividad.feed(project, len(rows), branch)
                            self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                            for cut in range(1, len(rows) + 1):
                                self.assertEqual(actividad.feed(project, cut, branch), recovered[:cut])
                            self.assertEqual(recovered[3]["actor"], "Nara")
                            self.assertNotIn("Atlas", repr(recovered[:11]))
                            for secret in ("137", "plaza-privada", "original privado"):
                                self.assertNotIn(secret, repr(recovered))
                            self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                              for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                             [(5, "Nara", 0), (13, "Atlas", 7)])
                    for cut in range(1, len(rows) + 1):
                        with self.subTest(fase=phase, convocatoria=call, plaza=slot, corte=cut,
                                          independiente=independent):
                            panel = actividad.founder_activity(project, cut)
                            expected = ["Nara"] if cut >= 4 else []
                            if cut >= 6:
                                expected = ["Atlas", "Nara"] if cut >= 12 else ["Nara", None]
                            self.assertEqual([a["actor"] for a in panel["authors"]], expected)
                            if cut < 12:
                                self.assertNotIn("Atlas", repr(panel))
                            # El informe de mercado no liquida una llamada del fondo.
                            self.assertFalse(any(a["measured_runs"] for a in panel["authors"]))

    def test_reconexion_fase_con_convocatoria_republicada_o_sin_identificar(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="propuestas", task_version="t1")
        call = dict(task, role="round_proposal")
        other = dict(task, task_version="t2")
        cases = {
            "republicada": ([(None, "market.publish", call), (None, "market.publish", task)], other),
            "papel desconocido": ([("e1", "market.publish", call),
                                   ("e1", "market.publish", dict(task, role="historico"))], {}),
            "sin identificador": ([(None, "market.publish", dict(role="round_proposal"))], {}),
            "sin convocatoria": ([(None, "round.start", {})], {}),
            "solo depósito": ([(None, "round.initial", task)], other),
        }
        for name, (calls, independent) in cases.items():
            for phase in ("criticar", "decidir"):
                rows = [
                    ("e1", "round.reveal", "sistema", {}),
                    *((event, kind, "sistema", data) for event, kind, data in calls),
                    # Sin tarea o con otra versión, la fase conserva su atribución.
                    ("e1", "market.reserve", "Nara", dict(independent, founder=True, agent_id="Nara",
                                                          phase=phase, reservation_id="publica")),
                    ("e1", "market.report", "Nara", dict(reservation_id="publica", tokens=0, complete=True)),
                    ("e1", "market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas",
                                                          phase=phase, reservation_id="privada")),
                    ("e1", "market.report", "Atlas", dict(reservation_id="privada", tokens=137)),
                    ("e1", "round.start", "sistema", {}),
                    ("e1", "round.initial", "Atlas", dict(task, proposal="original privado")),
                    ("e1", "round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                    ("e1", "round.reveal", "sistema", {}),
                    ("e1", "market.report", "Atlas", dict(reservation_id="privada", tokens=7, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id=event, event__question_id="P1" if event else None, data=data, reason="")
                    for n, (event, kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    return history.filter(sequence__lte=until)

                with (self.subTest(caso=name, fase=phase),
                      patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                    recovered = actividad.feed(project, len(rows), "P1")
                    self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                    for cut in range(1, len(rows) + 1):
                        previous = actividad.feed(project, cut, "P1")
                        self.assertEqual(previous, recovered[:cut])
                        panel = actividad.founder_activity(project, cut)
                        if cut < len(rows) - 1:
                            self.assertNotIn("Atlas", repr((previous, panel)))
                        if cut >= len(calls) + 4:
                            expected = ["Nara", None] if cut < len(rows) - 1 else ["Atlas", "Nara"]
                            self.assertEqual([a["actor"] for a in panel["authors"]], expected)
                    for secret in ("privada", "original privado", "137"):
                        self.assertNotIn(secret, repr(recovered))
                    self.assertEqual([(e["actor"], a["valor"]) for e in recovered
                                      for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                     [("Nara", 0), ("Atlas", 7)])

    def test_reconexion_republicar_como_revision_no_abre_las_propuestas(self):
        from servidor.administracion import actividad
        from servidor.agentes import consumo
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="propuestas", task_version="t1")
        other = dict(task, task_version="t2")
        private = dict(reservation_id="plaza-privada")

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        def readings(pk, events, leases):
            return {"plaza-privada": {"llamada": _obs("measured", 17)}}

        for role in ({}, dict(role="review", phase="criticar")):
            rows = [
                ("round.reveal", "sistema", {}),
                ("market.publish", "sistema", dict(task, role="round_proposal")),
                ("market.publish", "sistema", dict(task, role="review")),
                ("market.report", "Atlas", dict(task, tokens=137)),
                ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas", **private, **role)),
                ("usage.founder", "Atlas", dict(entry=10)),
                ("market.report", "Atlas", dict(private, tokens=137, complete=True)),
                ("market.reserve", "Nara", dict(other, founder=True, agent_id="Nara",
                                                 reservation_id="otra", role="review")),
                ("market.report", "Nara", dict(reservation_id="otra", tokens=0, complete=True)),
                ("round.initial", "Atlas", dict(task, proposal="original privado")),
                ("round.initial", "Sol", dict(proposal="Otra propuesta independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "Atlas", dict(private, tokens=17, complete=True)),
                # Tras la apertura se puede heredar el papel de la republicación.
                ("market.reserve", "Nara", dict(task, founder=True, agent_id="Nara", reservation_id="nueva")),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e1", event__question_id="P1", data=data, reason="")
                for n, (kind, actor, data) in enumerate(rows, 1))
            with (self.subTest(papel=role), patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                  patch.object(consumo, "runs_at_cut", readings)):
                recovered = actividad.feed(project, len(rows), "P1")
                for cut in range(1, len(rows) + 1):
                    previous = actividad.feed(project, cut, "P1")
                    self.assertEqual(previous, recovered[:cut])
                    panel = actividad.founder_activity(project, cut)
                    if cut < 12:
                        self.assertNotIn("Atlas", repr((previous, panel)))
                    if cut >= 6:
                        self.assertEqual([(a["actor"], a["measured"]) for a in panel["authors"]
                                          if a["measured_runs"]], [(None if cut < 12 else "Atlas", 17)])
                self.assertEqual(recovered[-1]["actor"], "Nara")
                self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                  for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                 [(9, "Nara", 0), (13, "Atlas", 17)])
                for secret in ("137", "plaza-privada", "original privado"):
                    self.assertNotIn(secret, repr(recovered))

    def test_reconexion_papel_publico_no_abre_un_deposito_pendiente(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        partial = dict(task_id="propuestas")
        blank = dict(partial, task_version="")
        task = dict(partial, task_version="t1")
        version = dict(partial, task_version="t2")
        other = dict(task_id="revision", task_version="t1")
        private = dict(reservation_id="plaza-privada")
        public = dict(reservation_id="plaza-publica")
        run = dict(private, session_id="s", run_id="llamada")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run, reserved_tokens=190, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run, tokens=0, micros=0, source="adapter")),
        ]

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        slot = dict(partial, founder=False, role="round_proposal")
        # Antecedente sin convocatoria y revisión que sigue siendo independiente.
        cases = {
            "depósito general": ((None, "round.initial", "sistema", task), version),
            "depósito sin versión": ((None, "round.initial", "sistema", partial), other),
            "depósito con versión vacía": ((None, "round.initial", "sistema", blank), other),
            "depósito del evento": (("e1", "round.initial", "sistema", task), version),
            "plaza general": ((None, "market.reserve", "externo", dict(slot, reservation_id="general")), other),
            "plaza general sin clave": ((None, "market.reserve", "externo", slot), other),
        }
        for name, (prior, independent) in cases.items():
            for phase in ({}, dict(phase="criticar"), dict(phase="decidir")):
                for current in (task, partial):
                    founder = dict(phase, founder=True, role="review", session_id="s")
                    rows = [
                        ("e1", "round.reveal", "sistema", {}),
                        prior,
                        # Otra tarea o versión conserva su autor y el cero medido.
                        ("e1", "market.reserve", "Nara", dict(independent, agent_id="Nara", **founder, **public)),
                        ("e1", "market.report", "Nara", dict(public, tokens=0, complete=True)),
                        ("e1", "market.reserve", "Atlas", dict(current, agent_id="Atlas", **founder, **private)),
                        ("e1", "usage.founder", "Atlas", dict(entry=10)),
                        # Solo la plaza permite identificar la tarea del informe.
                        ("e1", "market.report", "Atlas", dict(private, tokens=137, complete=True)),
                        ("e1", "project.resume", "sistema", {}),
                        ("e1", "round.initial", "Atlas", dict(task, proposal="original privado")),
                        ("e1", "usage.founder", "Atlas", dict(entry=11)),
                        ("e1", "market.report", "Atlas", dict(private, tokens=137)),
                        ("e1", "round.initial", "Lira", dict(proposal="Contraste independiente")),
                        ("e1", "round.reveal", "sistema", {}),
                        ("e1", "market.report", "Atlas", dict(private, tokens=7, complete=True)),
                    ]
                    history = Historial(SimpleNamespace(
                        sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                        event_id=event, event__question_id="P1" if event else None, data=data, reason="")
                        for n, (event, kind, actor, data) in enumerate(rows, 1))

                    def timeline(pk, *, until=None):
                        return history.filter(sequence__lte=until)

                    with (patch.object(actividad, "timeline", timeline),
                          patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                          patch.object(FounderEvent.objects, "filter", ledger)):
                        for branch in (None, "P1"):
                            with self.subTest(antecedente=name, fase=phase, plaza=current, rama=branch):
                                recovered = actividad.feed(project, len(rows), branch)
                                self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                                for cut in range(1, len(rows) + 1):
                                    self.assertEqual(actividad.feed(project, cut, branch), recovered[:cut])
                                self.assertEqual(recovered[2]["actor"], "Nara")
                                self.assertNotIn("Atlas", repr(recovered[:13]))
                                for secret in ("137", "plaza-privada", "original privado", "externo"):
                                    self.assertNotIn(secret, repr(recovered))
                                self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                                  for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                                 [(4, "Nara", 0), (14, "Atlas", 7)])
                        for cut in range(1, len(rows) + 1):
                            with self.subTest(antecedente=name, fase=phase, plaza=current, corte=cut):
                                panel = actividad.founder_activity(project, cut)
                                # autor, sin informe, reservado y llamadas medidas
                                expected = [("Nara", 1, 0, 0)] if cut >= 3 else []
                                if cut >= 5:
                                    usage = (1, 0, 0) if cut == 5 else (0, 190, 0) if cut < 10 else (0, 0, 1)
                                    if cut >= 13:
                                        expected.insert(0, ("Atlas", *usage))
                                    else:
                                        expected.append((None, *usage))
                                self.assertEqual([(a["actor"], a["unreported"], a["reserved"], a["measured_runs"])
                                                  for a in panel["authors"]], expected)
                                self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                                 [(13, "Atlas")] if cut >= 13 else [])
                                if cut < 13:
                                    self.assertNotIn("Atlas", repr(panel))

    def test_reconexion_revision_externa_espera_la_propuesta_general_sin_version(self):
        from servidor.administracion import actividad

        partial = dict(task_id="propuestas")
        task = dict(partial, task_version="t1")
        lease = dict(reservation_id="privada")
        review = dict(reservation_id="revision")
        for kind, reference in (("market.publish", partial), ("market.publish", dict(partial, task_version="")),
                                ("round.initial", partial), ("round.initial", task)):
            rows = [
                (None, kind, "sistema", dict(reference, role="round_proposal")),
                ("e1", "market.reserve", "otro", dict(review, task_id="ajena", task_version="t1",
                                                      founder=False, role="review")),
                ("e1", "market.report", "otro", dict(review, tokens=0, complete=True)),
                ("e1", "market.reserve", "externo", dict(task, founder=False, role="review", **lease)),
                ("e1", "market.report", "externo", dict(lease, tokens=137, complete=True)),
                ("e1", "round.start", "sistema", {}),
                ("e1", "round.initial", "externo", dict(proposal="original privado")),
                ("e1", "market.report", "externo", dict(lease, tokens=137)),
                ("e1", "round.initial", "Lira", dict(proposal="Contraste independiente")),
                ("e1", "round.reveal", "sistema", {}),
                ("e1", "market.report", "externo", dict(lease, tokens=7, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=movement, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=event, event__question_id="P1" if event else None, data=data)
                for n, (event, movement, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1"):
                    with self.subTest(antecedente=kind, tarea=reference, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                        self.assertEqual(recovered[1]["actor"], "otro")
                        self.assertNotIn("externo", repr(recovered[:-1]))
                        for private in ("137", "privada", "original privado"):
                            self.assertNotIn(private, repr(recovered))
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(3, "otro", 0), (11, "externo", 7)])

    def test_reconexion_revision_externa_con_convocatoria_local_sin_version_fiable(self):
        from servidor.administracion import actividad

        partial = dict(task_id="propuestas")
        blank = dict(partial, task_version="")
        task = dict(partial, task_version="t1")
        other = dict(partial, task_version="t2")
        review = dict(founder=False, role="review")
        lease = dict(reservation_id="plaza-privada")
        for call, slot in ((partial, task), (blank, task), (task, partial), (task, blank),
                           (partial, partial), (task, task)):
            independent = other if call == task else dict(task_id="ajena", task_version="t1")
            rows = [
                ("market.publish", "sistema", dict(call, role="round_proposal")),
                ("market.reserve", "externo", dict(slot, **review, **lease)),
                # El informe solo identifica la plaza, sin repetir la tarea.
                ("market.report", "externo", dict(lease, tokens=137, complete=True)),
                ("market.reserve", "otro", dict(independent, reservation_id="revision", **review)),
                ("market.report", "otro", dict(reservation_id="revision", tokens=0, complete=True)),
                ("round.start", "sistema", {}),
                ("round.initial", "externo", dict(task, proposal="original privado")),
                ("market.renew", "externo", lease),
                ("market.report", "externo", dict(lease, tokens=137)),
                ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "externo", dict(lease, tokens=7, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e1", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1"):
                    with self.subTest(convocatoria=call, plaza=slot, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                        self.assertEqual(recovered[3]["actor"], "otro")
                        self.assertNotIn("externo", repr(recovered[:-1]))
                        for secret in ("137", "plaza-privada", "original privado"):
                            self.assertNotIn(secret, repr(recovered))
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(5, "otro", 0), (12, "externo", 7)])

    def test_reconexion_propuesta_declarada_solo_en_la_plaza_con_version_parcial(self):
        from servidor.administracion import actividad

        partial = dict(task_id="propuestas")
        task = dict(partial, task_version="t1")
        review = dict(founder=False, role="review")
        for original, slot in ((partial, task), (task, partial), (partial, partial)):
            independent = dict(task, task_version="t2") if original == task else dict(task, task_id="otra")
            for declaration in (dict(role="round_proposal"), dict(phase="proponer")):
                rows = [
                    ("market.reserve", "Atlas", dict(original, founder=True, agent_id="Atlas",
                                                     reservation_id="original", **declaration)),
                    ("market.reserve", "externo", dict(slot, reservation_id="privada", **review)),
                    ("market.report", "externo", dict(reservation_id="privada", tokens=137, complete=True)),
                    ("market.reserve", "otro", dict(independent, reservation_id="revision", **review)),
                    ("market.report", "otro", dict(reservation_id="revision", tokens=0, complete=True)),
                    ("round.start", "sistema", {}),
                    ("round.initial", "Atlas", dict(task, proposal="texto privado")),
                    ("market.renew", "externo", dict(reservation_id="privada")),
                    ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                    ("round.reveal", "sistema", {}),
                    ("market.report", "externo", dict(reservation_id="privada", tokens=7, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id="e1", event__question_id="P1", data=data)
                    for n, (kind, actor, data) in enumerate(rows, 1))
                with (self.subTest(original=original, plaza=slot, declaracion=declaration),
                      patch.object(actividad, "timeline", return_value=history)):
                    for branch in (None, "P1"):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                        for secret in ("externo", "Atlas", "privada", "texto privado", "137"):
                            self.assertNotIn(secret, repr(recovered[:-1]))
                        self.assertEqual(recovered[3]["actor"], "otro")
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(5, "otro", 0), (11, "externo", 7)])

    def test_reconexion_otra_plaza_no_acredita_por_si_sola_la_revision_externa(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1", founder=False)
        slot = dict(task, reservation_id="anterior")
        review = dict(task, reservation_id="revision", role="review")
        for actor, prior, current in (
                ("mismo", slot, review),
                ("otro", task, review),
                ("otro", dict(slot, role="review"), review),
                ("otro", dict(slot, task_version="t2"), review),
                ("otro", dict(slot, agent_id="otro"), dict(review, agent_id="mismo")),
                ("otro", dict(slot, founder=True), review)):
            rows = [
                ("market.publish", "sistema", dict(task_id="propuestas", role="round_proposal")),
                ("market.reserve", actor, prior),
                ("market.reserve", "mismo", current),
                ("market.report", "mismo", dict(reservation_id="revision", tokens=137)),
                ("round.reveal", "sistema", {}),
                ("market.report", "mismo", dict(reservation_id="revision", tokens=0, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=owner, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e1", event__question_id="P1", data=data)
                for n, (kind, owner, data) in enumerate(rows, 1))
            with (self.subTest(titular=actor, previa=prior, revision=current),
                  patch.object(actividad, "timeline", return_value=history)):
                recovered = actividad.feed("ficticio", len(rows), "P1")
                for cut in range(1, len(rows) + 1):
                    self.assertEqual(actividad.feed("ficticio", cut, "P1"), recovered[:cut])
                self.assertEqual([e["actor"] for e in recovered[1:4]], [None, None, None])
                self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                  for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                 [(6, "mismo", 0)])

    def test_reconexion_dos_plazas_sin_version_no_acreditan_una_revision_separada(self):
        from itertools import product
        from servidor.administracion import actividad

        partial = dict(task_id="propuestas")
        blank = dict(partial, task_version="")
        full = dict(partial, task_version="t1")
        lease = dict(reservation_id="clave-privada")
        other = dict(reservation_id="clave-ajena")
        for call, slot, current in product((partial, blank), (partial, blank, full), (partial, blank, full)):
            rows = [
                ("market.publish", "sistema", dict(call, role="round_proposal")),
                ("market.reserve", "titular", dict(slot, founder=False, reservation_id="clave-anterior")),
                # Una tarea ajena bien identificada conserva autor y cero medido.
                ("market.reserve", "revisor", dict(other, task_id="ajena", task_version="t1",
                                                   founder=False, role="review")),
                ("market.report", "revisor", dict(other, tokens=0, complete=True)),
                ("market.reserve", "externo", dict(current, founder=False, role="review", **lease)),
                # El informe solo cita la plaza, sin repetir la tarea.
                ("market.report", "externo", dict(lease, tokens=137, complete=True)),
                ("round.start", "sistema", {}),
                ("round.initial", "titular", dict(proposal="original privado")),
                ("market.report", "externo", dict(lease, tokens=137)),
                ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "externo", dict(lease, tokens=7, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e1", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            # Solo dos atribuciones completas y coincidentes separan la revisión.
            separate = slot is full and current is full
            expected = [(4, "revisor", 0), (12, "externo", 7)]
            if separate:
                expected[1:1] = [(6, "externo", 137), (9, "externo", 137)]
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1"):
                    with self.subTest(convocatoria=call, previa=slot, revision=current, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                        for cut in range(1, len(rows) + 1):
                            previous = actividad.feed("ficticio", cut, branch)
                            self.assertEqual(previous, recovered[:cut])
                            self.assertNotIn("titular", repr(previous))
                            if cut < len(rows) and not separate:
                                for private in ("externo", "137"):
                                    self.assertNotIn(private, repr(previous))
                        for private in ("clave-", "original privado"):
                            self.assertNotIn(private, repr(recovered))
                        self.assertEqual(recovered[2]["actor"], "revisor")
                        self.assertEqual(recovered[4]["actor"], "externo" if separate else None)
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"], expected)

    def test_reconexion_deposito_pendiente_prevalece_sobre_la_revision_de_cualquier_plaza(self):
        from itertools import product
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        partial = dict(task_id="propuestas")
        blank = dict(partial, task_version="")
        task = dict(partial, task_version="t1")
        version = dict(partial, task_version="t2")
        other = dict(task_id="revision", task_version="t1")
        private = dict(reservation_id="plaza-privada")
        public = dict(reservation_id="plaza-publica")
        # El depósito puede ser general o del propio evento, sin convocatoria previa.
        for founder, origin, deposit, slot, phase in product(
                (True, False), (None, "e1"), (task, partial, blank), (task, partial, blank),
                ({}, dict(phase="criticar"), dict(phase="decidir"))):
            author, reviewer = ("Atlas", "Nara") if founder else ("externo", "otro")
            # Otra versión solo es independiente si el depósito identifica la suya.
            independent = version if deposit is task else other
            role = dict(phase, role="review", founder=founder)
            rows = [
                ("e1", "round.reveal", "sistema", {}),
                (origin, "round.initial", "sistema", dict(deposit, proposal="original privado")),
                ("e1", "market.reserve", reviewer, dict(independent, agent_id=reviewer, **role, **public)),
                ("e1", "market.report", reviewer, dict(public, tokens=0, complete=True)),
                ("e1", "market.reserve", author, dict(slot, agent_id=author, **role, **private)),
                # Solo la plaza permite identificar la tarea del informe.
                ("e1", "market.report", author, dict(private, tokens=137, complete=True)),
                ("e1", "project.resume", "sistema", {}),
                ("e1", "round.initial", author, dict(task, proposal="original privado")),
                ("e1", "market.report", author, dict(private, tokens=137)),
                ("e1", "round.initial", "Lira", dict(proposal="Contraste independiente")),
                ("e1", "round.reveal", "sistema", {}),
                ("e1", "market.report", author, dict(private, tokens=7, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=event, event__question_id="P1" if event else None, data=data, reason="")
                for n, (event, kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                return history.filter(sequence__lte=until)

            with (self.subTest(fundadora=founder, evento=origin, deposito=deposit, plaza=slot, fase=phase),
                  patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                for branch in (None, "P1"):
                    recovered = actividad.feed(project, len(rows), branch)
                    self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                    for cut in range(1, len(rows) + 1):
                        self.assertEqual(actividad.feed(project, cut, branch), recovered[:cut])
                    self.assertEqual(recovered[2]["actor"], reviewer)
                    self.assertNotIn(author, repr(recovered[:11]))
                    for secret in ("137", "plaza-privada", "original privado"):
                        self.assertNotIn(secret, repr(recovered))
                    self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                      for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                     [(4, reviewer, 0), (12, author, 7)])
                for cut in range(1, len(rows) + 1):
                    panel = actividad.founder_activity(project, cut)
                    # Las plazas externas no figuran en la lectura de fundadores.
                    expected = []
                    if founder and cut >= 3:
                        expected.append(reviewer)
                        if cut >= 11:
                            expected.insert(0, author)
                        elif cut >= 5:
                            expected.append(None)
                    # El informe de mercado no liquida una llamada del fondo.
                    self.assertEqual([(a["actor"], a["unreported"], a["measured_runs"])
                                      for a in panel["authors"]], [(actor, 1, 0) for actor in expected])
                    self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                     [(11, author)] if founder and cut >= 11 else [])
                    if cut < 11:
                        self.assertNotIn(author, repr(panel))

    def test_reconexion_revision_anterior_al_deposito_o_convocatoria(self):
        from servidor.administracion import actividad
        from servidor.agentes import consumo
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        partial = dict(task_id="propuestas")
        task = dict(partial, task_version="t1")
        lease = dict(reservation_id="clave-privada")
        other = dict(reservation_id="otra-clave")
        for kind, evidence, slot in (
                ("round.initial", task, task),
                ("round.initial", partial, task),
                ("round.initial", task, partial),
                ("market.publish", dict(partial, role="round_proposal"), task),
                ("market.reserve", dict(task, role="round_proposal", reservation_id="original"), task)):
            independent = (dict(task, task_version="t2") if "task_version" in evidence
                           else dict(task, task_id="otra"))
            for founder in (False, True):
                author = "Atlas" if founder else "externo"
                review = dict(role="review", founder=founder, agent_id=author)
                rows = [
                    ("market.reserve", author, dict(slot, **review, **lease)),
                    ("market.reserve", "otro", dict(independent, founder=False, role="review", **other)),
                    (kind, "sistema", evidence),
                    ("market.renew", author, lease),
                    ("market.report", author, dict(lease, tokens=137, complete=True)),
                    ("market.report", author, dict(slot, tokens=137, **lease)),
                    ("market.report", "otro", dict(other, tokens=0, complete=True)),
                    ("usage.founder", author, dict(entry=10)) if founder else ("project.resume", "sistema", {}),
                    ("round.reveal", "sistema", {}),
                    ("market.report", author, dict(lease, tokens=7, complete=True)),
                ]
                if kind == "round.initial":
                    rows.insert(-2, ("round.initial", "Lira", dict(proposal="Contraste independiente")))
                history = Historial(SimpleNamespace(
                    sequence=n, kind=movement, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id="e1", event__question_id="P1", data=data, reason="")
                    for n, (movement, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    return history.filter(sequence__lte=until)

                with (self.subTest(movimiento=kind, indicio=evidence, plaza=slot, fundadora=founder),
                      patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                      patch.object(consumo, "runs_at_cut", return_value={
                          "clave-privada": {"intento": _obs("measured", 0)}})):
                    for branch in (None, "P1"):
                        recovered = actividad.feed(project, len(rows), branch)
                        self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed(project, cut, branch), recovered[:cut])
                        # La reserva era pública en su corte. El depósito solo
                        # restringe las actualizaciones a partir del suyo.
                        self.assertEqual(recovered[0]["actor"], author)
                        self.assertEqual([e["actor"] for e in recovered[3:6]], [None] * 3)
                        self.assertNotIn("clave-privada", repr(recovered))
                        self.assertNotIn("137", repr(recovered))
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(7, "otro", 0), (len(rows), author, 7)])
                    for cut in range(1, len(rows) + 1):
                        panel = actividad.founder_activity(project, cut)
                        actor = None if 3 <= cut < len(rows) - 1 else author
                        self.assertEqual([(a["actor"], a["measured_runs"], a["measured"])
                                          for a in panel["authors"]],
                                         [(actor, int(cut >= 8), 0)] if founder else [])

    def test_reconexion_deposito_e_informe_solo_citan_la_plaza(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        lease = dict(reservation_id="reserva-privada")
        task = dict(task_id="propuestas", task_version="t1")
        for slot in (task, dict(task_id="propuestas"), {}):
            for founder in (False, True):
                author = "Atlas" if founder else "externo"
                review = dict(role="review", founder=founder, agent_id=author)
                rows = [
                    ("market.reserve", author, dict(slot, **review, **lease)),
                    ("market.reserve", "otro", dict(task_id="otra", task_version="t1", role="review",
                                                      founder=False, reservation_id="independiente")),
                    ("round.initial", author, dict(lease, proposal="original privado")),
                    ("market.renew", author, lease),
                    ("market.report", author, dict(lease, tokens=137, complete=True)),
                    ("market.report", "otro", dict(reservation_id="independiente", tokens=0, complete=True)),
                    ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                    ("round.reveal", "sistema", {}),
                    ("round.start", "sistema", {}),
                    ("round.initial", "otro", task),
                    ("market.report", author, dict(lease, tokens=7, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id="e1", event__question_id="P1", data=data, reason="")
                    for n, (kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    return history.filter(sequence__lte=until)

                with (self.subTest(plaza=slot, fundadora=founder),
                      patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                    for branch in (None, "P1"):
                        recovered = actividad.feed(project, len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed(project, cut, branch), recovered[:cut])
                        self.assertEqual(recovered[0]["actor"], author)
                        self.assertEqual([e["actor"] for e in recovered[2:5]], [None] * 3)
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(6, "otro", 0), (11, author, 7)])
                        for secret in ("reserva-privada", "original privado", "137"):
                            self.assertNotIn(secret, repr(recovered))
                    for cut in range(1, len(rows) + 1):
                        panel = actividad.founder_activity(project, cut)
                        actor = None if 3 <= cut < 8 else author
                        self.assertEqual([row["actor"] for row in panel["authors"]],
                                         [actor] if founder else [])
                        self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                         [(8, author)] if founder and cut >= 8 else [])

    def test_reconexion_deposito_recupera_la_version_de_la_plaza_pendiente(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        review = dict(task, role="review", founder=False)
        rows = [
            ("market.reserve", "externo", dict(review, reservation_id="primera")),
            ("market.reserve", "otro", dict(review, task_version="t2", reservation_id="segunda")),
            ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas", reservation_id="original")),
            ("round.initial", "Atlas", dict(reservation_id="original")),
            ("market.report", "externo", dict(reservation_id="primera", tokens=137)),
            ("market.report", "otro", dict(reservation_id="segunda", tokens=0, complete=True)),
            ("round.initial", "Lira", dict(proposal="Contraste independiente")),
            ("round.reveal", "sistema", {}),
            ("market.report", "externo", dict(reservation_id="primera", tokens=7, complete=True)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e1", event__question_id="P1", data=data)
            for n, (kind, actor, data) in enumerate(rows, 1))
        with patch.object(actividad, "timeline", return_value=history):
            recovered = actividad.feed("ficticio", len(rows), "P1")
            for cut in range(1, len(rows) + 1):
                self.assertEqual(actividad.feed("ficticio", cut, "P1"), recovered[:cut])
            self.assertIsNone(recovered[4]["actor"])
            self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                              for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                             [(6, "otro", 0), (9, "externo", 7)])

    def test_reconexion_deposito_parcial_recupera_solo_la_version_omitida(self):
        from itertools import product
        from servidor.administracion import actividad
        from servidor.agentes import consumo
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        partial = dict(task_id="propuestas")
        task = dict(partial, task_version="t1")
        # La plaza del original puede estar sellada desde su reserva o ser
        # pública hasta que el depósito la cita.
        for reference, role, founder in product(
                (partial, dict(partial, task_version=""), dict(partial, task_version=None),
                 dict(task_version="t1"), task),
                ({}, dict(role="review")), (False, True)):
            reviewer = "Nara" if founder else "otro"
            rows = [
                ("market.reserve", "externo", dict(task, role="review", founder=False,
                                                   reservation_id="clave-primera")),
                ("market.reserve", reviewer, dict(task, task_version="t2", role="review", founder=founder,
                                                  agent_id=reviewer, reservation_id="clave-segunda")),
                ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas",
                                                 reservation_id="clave-original", **role)),
                ("round.initial", "Atlas", dict(reference, reservation_id="clave-original",
                                                proposal="original privado")),
                ("market.report", "externo", dict(reservation_id="clave-primera", tokens=137)),
                ("market.report", reviewer, dict(reservation_id="clave-segunda", tokens=0, complete=True)),
                ("usage.founder", "Nara", dict(entry=10)) if founder else ("project.resume", "sistema", {}),
                ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "externo", dict(reservation_id="clave-primera", tokens=7, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e1", event__question_id="P1", data=data, reason="")
                for n, (kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                return history.filter(sequence__lte=until)

            with (self.subTest(deposito=reference, papel=role, fundadora=founder),
                  patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                  patch.object(consumo, "runs_at_cut", return_value={
                      "clave-segunda": {"intento": _obs("measured", 0)}})):
                for branch in (None, "P1"):
                    recovered = actividad.feed(project, len(rows), branch)
                    self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                    for cut in range(1, len(rows) + 1):
                        self.assertEqual(actividad.feed(project, cut, branch), recovered[:cut])
                    self.assertEqual([e["actor"] for e in recovered[:6]],
                                     ["externo", reviewer, "Atlas" if role else None, None, None, reviewer])
                    for secret in ("137", "clave-", "original privado"):
                        self.assertNotIn(secret, repr(recovered))
                    self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                      for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                     [(6, reviewer, 0), (10, "externo", 7)])
                sealed = 4 if role else 3
                for cut in range(1, len(rows) + 1):
                    panel = actividad.founder_activity(project, cut)
                    # autor, sin informe, llamadas medidas y tokens
                    expected = [("Nara", int(cut < 7), int(cut >= 7), 0)] if founder and cut >= 2 else []
                    if sealed <= cut < 9:
                        expected.append((None, 1, 0, 0))
                    elif cut >= 3:
                        expected.insert(0, ("Atlas", 1, 0, 0))
                    self.assertEqual([(a["actor"], a["unreported"], a["measured_runs"], a["measured"])
                                      for a in panel["authors"]], expected)
                    self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                     [(9, "Atlas")] if cut >= 9 else [])

    def test_reconexion_deposito_parcial_exige_titular_de_la_plaza(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="propuestas", founder=True)
        review = dict(task, task_version="t2", role="review", agent_id="Nara",
                      reservation_id="clave-revision", session_id="sesion-revision")
        original = dict(task, task_version="t1", role="round_proposal", agent_id="Atlas",
                        reservation_id="clave-original", session_id="sesion-original")
        partial = dict(task_id="propuestas", reservation_id="clave-original", proposal="texto privado")
        run = dict(project_id=project.pk, agent_id="Nara", reservation_id="clave-revision",
                   session_id="sesion-revision", run_id="intento-privado")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Nara",
                            data=dict(run, reserved_tokens=45, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Nara",
                            data=dict(run, tokens=0, micros=0, source="adapter")),
        ]

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        for actor, deposit, matches in (
                ("Atlas", partial, True),
                ("Nara", partial, False),
                ("Atlas", dict(partial, agent_id="Nara"), False)):
            rows = [
                ("market.reserve", "Nara", review),
                ("usage.founder", "Nara", dict(entry=10)),
                ("usage.founder", "Nara", dict(entry=11)),
                ("market.reserve", "Atlas", original),
                ("round.initial", actor, deposit),
                ("market.report", "Atlas", dict(reservation_id="clave-original", tokens=137)),
                ("market.report", "Nara", dict(reservation_id="clave-revision", tokens=0, complete=True)),
                ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "Nara", dict(reservation_id="clave-revision", tokens=0, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, project_id=project.pk, event_id="e1", event__question_id="P1",
                kind=kind, actor_id=author, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                data=data, reason="") for n, (kind, author, data) in enumerate(rows, 1))
            with (self.subTest(autor=actor, declarado=deposit.get("agent_id")),
                  patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                  patch.object(FounderEvent.objects, "filter", ledger)):
                recovered = actividad.feed(project, len(rows), "P1")
                for cut in range(1, len(rows) + 1):
                    prefix = actividad.feed(project, cut, "P1")
                    self.assertEqual(prefix, recovered[:cut])
                    panel = actividad.founder_activity(project, cut)
                    visible = matches or cut < 5 or cut >= 9
                    measured = [(a["actor"], a["measured"]) for a in panel["authors"] if a["measured_runs"]]
                    self.assertEqual(measured, [("Nara" if visible else None, 0)] if cut >= 3 else [])
                    self.assertEqual(sum(a["reserved"] for a in panel["authors"]), 45 if cut == 2 else 0)
                    if cut < 9:
                        self.assertNotIn("Atlas", repr((prefix, panel)))
                        self.assertEqual(panel["milestones"], [])
                    for secret in ("137", "clave-", "sesion-", "intento-privado", "texto privado"):
                        self.assertNotIn(secret, repr((prefix, panel)))
                self.assertIsNone(recovered[5]["actor"])
                self.assertEqual(recovered[6]["actor"], "Nara" if matches else None)
                self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                  for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                 [(7, "Nara", 0), (10, "Nara", 0)] if matches else [(10, "Nara", 0)])

    def test_reconexion_deposito_parcial_cita_una_plaza_general_o_de_otra_ronda(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="propuestas", task_version="t1")
        review = dict(role="review", founder=False)
        original = dict(task, founder=True, agent_id="Atlas", reservation_id="clave-original")
        first = ("e1", "market.reserve", "externo", dict(task, **review, reservation_id="clave-primera"))
        second = ("e1", "market.reserve", "otro", dict(task, **review, reservation_id="clave-segunda"))
        second[3]["task_version"] = "t2"
        reveal = ("e1", "round.reveal", "sistema", {})
        # Antecedentes, actores de su lectura y corte que abre la plaza citada.
        cases = {
            "general": ([first, second, (None, "market.reserve", "Atlas", original)],
                        ["externo", "otro", None], 3, None),
            "ronda anterior": ([("e1", "market.reserve", "Atlas", original),
                                ("e1", "round.initial", "Atlas", {}),
                                ("e1", "round.initial", "Lira", dict(proposal="Contraste anterior")),
                                reveal, first, second],
                               [None, None, None, "sistema", "externo", "otro"], 1, 4),
        }
        for name, (prior, actors, reserved, opened) in cases.items():
            for reference in (dict(task_id="propuestas"), dict(task_id="propuestas", task_version=""), {}):
                rows = [
                    *prior,
                    ("e1", "round.initial", "Atlas", dict(reference, reservation_id="clave-original",
                                                          proposal="original privado")),
                    ("e1", "market.report", "externo", dict(reservation_id="clave-primera", tokens=137)),
                    ("e1", "market.report", "otro", dict(reservation_id="clave-segunda", tokens=0, complete=True)),
                    ("e1", "round.initial", "Vega", dict(proposal="Contraste independiente")),
                    reveal,
                    ("e1", "market.report", "externo", dict(reservation_id="clave-primera", tokens=7, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id=event, event__question_id="P1" if event else None, data=data, reason="")
                    for n, (event, kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    return history.filter(sequence__lte=until)

                with (self.subTest(plaza=name, deposito=reference),
                      patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                    for branch in (None, "P1"):
                        recovered = actividad.feed(project, len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed(project, cut, branch), recovered[:cut])
                        self.assertEqual([e["actor"] for e in recovered],
                                         [*actors, None, None, "otro", None, "sistema", "externo"])
                        for secret in ("137", "clave-", "original privado"):
                            self.assertNotIn(secret, repr(recovered))
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(len(rows) - 3, "otro", 0), (len(rows), "externo", 7)])
                    for cut in range(1, len(rows) + 1):
                        # Citar la plaza no adelanta ni retira su propia apertura.
                        panel = actividad.founder_activity(project, cut)
                        author = "Atlas" if opened and cut >= opened else None
                        self.assertEqual([(a["actor"], a["unreported"]) for a in panel["authors"]],
                                         [(author, 1)] if cut >= reserved else [])

    def test_reconexion_deposito_contradictorio_no_toma_la_version_de_la_plaza(self):
        from servidor.administracion import actividad

        task =dict(task_id="propuestas", task_version="t1")
        version = dict(task, task_version="t2")
        for reference, slot in (
                (dict(task_version="t2"), version),
                (dict(task_id="propuestas", task_version=True), version),
                (dict(task_id="otra"), dict(version, task_id="otra"))):
            for role in ({}, dict(role="review")):
                rows = [
                    ("market.reserve", "externo", dict(slot, role="review", founder=False,
                                                       reservation_id="clave-revision")),
                    ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas",
                                                     reservation_id="clave-original", **role)),
                    ("round.initial", "Atlas", dict(reference, reservation_id="clave-original")),
                    ("market.report", "externo", dict(reservation_id="clave-revision", tokens=137)),
                    ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                    ("round.reveal", "sistema", {}),
                    ("market.report", "externo", dict(reservation_id="clave-revision", tokens=0, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id="e1", event__question_id="P1", data=data)
                    for n, (kind, actor, data) in enumerate(rows, 1))
                with (self.subTest(deposito=reference, papel=role),
                      patch.object(actividad, "timeline", return_value=history)):
                    recovered = actividad.feed("ficticio", len(rows), "P1")
                    for cut in range(1, len(rows) + 1):
                        self.assertEqual(actividad.feed("ficticio", cut, "P1"), recovered[:cut])
                    self.assertEqual([e["actor"] for e in recovered[2:4]], [None, None])
                    self.assertNotIn("137", repr(recovered))
                    self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                      for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                     [(7, "externo", 0)])

    def test_reconexion_deposito_discrepa_de_la_tarea_o_version_reservada(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="propuestas", task_version="t1")
        review = dict(role="review", founder=False)
        for declared in (dict(task, task_version="t2"), dict(task, task_id="otra")):
            rows = [
                ("market.reserve", "Nara", dict(task, role="review", founder=True,
                                               agent_id="Nara", reservation_id="previa")),
                ("market.reserve", "externo", dict(declared, **review, reservation_id="citada")),
                ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas",
                                                reservation_id="original")),
                ("round.initial", "Atlas", dict(declared, reservation_id="original")),
                ("market.report", "Nara", dict(reservation_id="previa", tokens=137)),
                ("market.report", "externo", dict(reservation_id="citada", tokens=137)),
                ("market.reserve", "otro", dict(task, **review, reservation_id="posterior")),
                ("market.report", "otro", dict(reservation_id="posterior", tokens=137)),
                ("market.reserve", "libre", dict(review, task_id="independiente", task_version="t1",
                                                 reservation_id="publica")),
                ("market.report", "libre", dict(reservation_id="publica", tokens=0, complete=True)),
                ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                ("round.reveal", "sistema", {}),
                ("market.report", "Nara", dict(reservation_id="previa", tokens=7, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e1", event__question_id="P1", data=data, reason="")
                for n, (kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                return history.filter(sequence__lte=until)

            with (self.subTest(deposito=declared),
                  patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                for branch in (None, "P1"):
                    recovered = actividad.feed(project, len(rows), branch)
                    for cut in range(1, len(rows) + 1):
                        self.assertEqual(actividad.feed(project, cut, branch), recovered[:cut])
                    self.assertEqual([e["actor"] for e in recovered[3:8]], [None] * 5)
                    self.assertNotIn("137", repr(recovered))
                    self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                      for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                     [(10, "libre", 0), (13, "Nara", 7)])
                for cut in range(3, len(rows) + 1):
                    panel = actividad.founder_activity(project, cut)
                    expected = (["Nara", None] if cut == 3 else
                                [None] if cut < 12 else ["Atlas", "Nara"])
                    self.assertEqual([a["actor"] for a in panel["authors"]], expected)
                    self.assertEqual([m["actor"] for m in panel["milestones"]],
                                     ["Atlas"] if cut >= 12 else [])

    def test_reconexion_revision_vinculada_a_su_propia_apertura(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        lease = dict(reservation_id="clave-privada")
        report = ("market.report", "externo", dict(lease, tokens=0, complete=True))
        for transition in ("round.reveal", "tree.revision"):
            rows = [
                ("market.reserve", "externo", dict(task, founder=False, role="review", **lease)),
                ("round.initial", "externo", task),
                report,
                ("round.initial", "Vega", dict(proposal="Contraste anterior")),
                (transition, "sistema", {}),
                ("round.start", "sistema", {}),
                ("round.initial", "otro", task),
                report,
                ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                ("round.reveal", "sistema", {}),
                report,
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e1", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            with (self.subTest(transicion=transition),
                  patch.object(actividad, "timeline", return_value=history)):
                recovered = actividad.feed("ficticio", len(rows), "P1")
                for cut in range(1, len(rows) + 1):
                    self.assertEqual(actividad.feed("ficticio", cut, "P1"), recovered[:cut])
                reports = [recovered[n - 1] for n in (3, 8, 11)]
                opened = transition == "round.reveal"
                self.assertEqual([e["actor"] for e in reports],
                                 [None, "externo", "externo"] if opened else [None] * 3)
                self.assertEqual([a["valor"] for e in reports for a in e.get("apuntes", ())],
                                 [0, 0] if opened else [])

    def test_reconexion_convocatoria_posterior_vincula_la_plaza_a_su_ronda(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="propuestas", task_version="t1")
        lease = dict(reservation_id="clave-privada")
        # Primer corte que permite volver a atribuir la plaza. Una ronda
        # abandonada no puede tomar prestada la apertura de la siguiente.
        for origin, transition, visible, opened in (
                ("e1", "round.reveal", 3, 8), ("e1", "round.start", 3, None),
                ("e1", "tree.revision", 3, None), ("e1", "round.reveal", 9, 13),
                (None, "round.reveal", 3, 8), (None, "tree.revision", 3, None)):
            for founder in (False, True):
                author = "Atlas" if founder else "externo"
                report = ("market.report", author, dict(lease, tokens=0, complete=True))
                rows = [
                    ("market.reserve", author, dict(task, **lease, role="review",
                                                     founder=founder, agent_id=author)),
                    ("market.reserve", "otro", dict(task_id="otra", task_version="t1",
                                                     reservation_id="independiente", role="review", founder=False)),
                    ("market.publish", "sistema", dict(task_id="propuestas", role="round_proposal",
                                                       visible_from=visible)),
                    ("round.start", "sistema", {}),
                    ("round.initial", "sistema", dict(proposal="original privado")),
                    ("market.report", author, dict(lease, tokens=137)),
                    ("round.initial", "Vega", dict(proposal="Contraste anterior")),
                    (transition, "sistema", {}),
                    report,
                    ("round.initial", "sistema", task),
                    report,
                    ("round.initial", "Lira", dict(proposal="Contraste independiente")),
                    ("round.reveal", "sistema", {}),
                    report,
                    ("market.report", "otro", dict(reservation_id="independiente", tokens=4)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id=origin if kind == "market.publish" else "e1",
                    event__question_id=None if kind == "market.publish" and origin is None else "P1",
                    data=data, reason="")
                    for n, (kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    return history.filter(sequence__lte=until)

                with (self.subTest(evento=origin, transicion=transition, visible=visible, fundadora=founder),
                      patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                    for branch in (None, "P1"):
                        recovered = actividad.feed(project, len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed(project, cut, branch),
                                             [e for e in recovered if e["orden"] <= cut])
                        self.assertEqual(recovered[0]["actor"], author)
                        for secret in ("clave-privada", "original privado", "137"):
                            self.assertNotIn(secret, repr(recovered))
                        expected = [(n, author, 0) for n in (9, 11, 14) if opened and n >= opened]
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [*expected, (15, "otro", 4)])
                        self.assertFalse(any(e["actor"] == author for e in recovered
                                             if 3 <= e["orden"] < (opened or 16)))
                    for cut in range(1, len(rows) + 1):
                        panel = actividad.founder_activity(project, cut)
                        actor = author if cut < 3 or (opened and cut >= opened) else None
                        self.assertEqual([(a["actor"], a["unreported"]) for a in panel["authors"]],
                                         [(actor, 1)] if founder else [])

    def test_reconexion_sin_evento_distingue_versiones_en_ronda_pendiente(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        for source in ("market.publish", "round.initial"):
            rows = [
                ("e1", "round.start", "sistema", {}),
                ("e1", source, "sistema", dict(task, role="round_proposal")),
                (None, "market.reserve", "externo", dict(task, founder=False, reservation_id="privada")),
                (None, "market.report", "externo", dict(reservation_id="privada", tokens=137)),
                (None, "market.reserve", "otro", dict(task, task_version="t2", founder=False,
                                                       reservation_id="otra")),
                (None, "market.report", "otro", dict(reservation_id="otra", tokens=0, complete=True)),
                ("e1", "round.reveal", "sistema", {}),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=event, event__question_id="P1" if event else None, data=data)
                for n, (event, kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history), self.subTest(origen=source):
                recovered = actividad.feed("ficticio", len(rows))
                for cut in range(1, len(rows) + 1):
                    self.assertEqual(actividad.feed("ficticio", cut), recovered[:cut])
                self.assertEqual([e["actor"] for e in recovered[2:6]], [None, None, "otro", "otro"])
                self.assertNotIn("apuntes", recovered[3])
                self.assertEqual(recovered[5]["apuntes"][0]["valor"], 0)

    def test_plaza_fundadora_general_no_anticipa_la_propuesta_de_una_rama(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="propuestas", task_version="t1")
        slot = dict(task, role="review", founder=True, agent_id="Atlas")
        # La convocatoria de propuestas prevalece sobre el papel de la plaza,
        # también en un histórico sin clave de reserva.
        for lease in (dict(reservation_id="privada"), {}):
            rows = [
                ("e1", "market.publish", "sistema", dict(task, role="round_proposal")),
                (None, "market.reserve", "Atlas", dict(slot, **lease)),
                (None, "market.report", "Atlas", dict(lease, tokens=137)),
                ("e1", "round.start", "sistema", {}),
                ("e1", "round.reveal", "sistema", {}),
                (None, "market.report", "Atlas", dict(lease, tokens=137)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=event, event__question_id="P1" if event else None, data=data, reason="")
                for n, (event, kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                return history.filter(sequence__lte=until)

            with (patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
                recovered = actividad.feed(project, len(rows))
                for cut in range(1, len(rows) + 1):
                    with self.subTest(plaza=lease, corte=cut):
                        self.assertEqual(actividad.feed(project, cut), recovered[:cut])
                        if lease:
                            panel = actividad.founder_activity(project, cut)
                            self.assertEqual([(a["actor"], a["unreported"], a["measured_runs"])
                                              for a in panel["authors"]], [(None, 1, 0)] if cut >= 2 else [])
                for private in ("Atlas", "137", "privada"):
                    self.assertNotIn(private, repr(recovered))

    def test_reconexion_no_hereda_visibilidad_ni_papel_de_otra_version(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        task = dict(task_id="tarea", task_version="t1")
        lease = dict(task, founder=True, agent_id="Atlas", session_id="s")
        rows = [
            ("actual", "market.publish", "sistema", dict(task, visible_from=5)),
            ("otra", "market.publish", "sistema", dict(task, role="review")),
            ("actual", "market.reserve", "Atlas", dict(lease, reservation_id="temprana")),
            ("actual", "market.release", "Atlas", dict(task, reservation_id="temprana")),
            ("actual", "market.reserve", "Atlas", dict(lease, reservation_id="vigente")),
            ("actual", "usage.founder", "Atlas", dict(entry=10)),
            ("otra", "round.reveal", "sistema", {}),
            ("actual", "market.report", "Atlas", dict(task, tokens=123)),
            ("actual", "round.initial", "Atlas", {}),
            ("actual", "round.initial", "Nara", {}),
            ("actual", "round.reveal", "sistema", {}),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id=event, event__question_id="P1", data=data, reason="")
            for n, (event, kind, actor, data) in enumerate(rows, 1))
        entry = SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                                data=dict(reservation_id="vigente", session_id="s", run_id="llamada",
                                          reserved_tokens=70, reserved_micros=1))

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial([entry] if entry.pk in pk__in and entry.kind in kind__in else [])

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", ledger)):
            recovered = actividad.feed(project, 11, "P1")
            self.assertEqual([e["orden"] for e in recovered], [2, 5, 6, 7, 8, 9, 10, 11])
            for cut in range(1, 12):
                with self.subTest(cut=cut):
                    previous = actividad.feed(project, cut, "P1")
                    panel = actividad.founder_activity(project, cut)
                    self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                    if cut < 11:
                        for token in ("Atlas", "Nara", "123"):
                            self.assertNotIn(token, repr((previous, panel)))
                    if cut < 5:
                        self.assertEqual(panel["authors"], [])
                        continue
                    author, = panel["authors"]
                    self.assertEqual(author["actor"], "Atlas" if cut == 11 else None)
                    self.assertEqual((author["unreported"], author["reserved"]),
                                     (1, 0) if cut == 5 else (0, 70))
            self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                             [(11, "Atlas · Nara")])

    def test_evidencia_explicita_de_la_convocatoria_permite_atribuir_en_publico(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-publico")
        task = dict(task_id="tarea-publica", task_version="t1")
        history = Historial([
            SimpleNamespace(sequence=1, kind="market.publish", actor_id="sistema",
                            occurred_at=datetime(2026, 1, 1, tzinfo=UTC), event_id="e",
                            event__question_id="P1", data=dict(task, role="review"), reason=""),
            SimpleNamespace(sequence=2, kind="market.reserve", actor_id="Nara",
                            occurred_at=datetime(2026, 1, 1, tzinfo=UTC), event_id="e",
                            event__question_id="P1", reason="",
                            data=dict(task, reservation_id="r-publica", session_id="s",
                                      agent_id="Nara", founder=True)),
        ])

        def timeline(pk, *, until=None):
            self.assertEqual(pk, project.pk)
            return history.filter(sequence__lte=until)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent.objects, "filter", return_value=Historial()),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__)):
            publico = actividad.founder_activity(project, 2)
            self.assertEqual([row["actor"] for row in publico["authors"]], ["Nara"])
            self.assertEqual(publico["authors"][0]["unreported"], 1)
            self.assertEqual([e["actor"] for e in actividad.feed(project, 2, "P1")],
                             ["sistema", "Nara"])
            # Sin el papel declarado, la misma reserva histórica queda anónima.
            del history[0].data["role"]
            ambiguo = actividad.founder_activity(project, 2)
            self.assertIsNone(ambiguo["authors"][0]["actor"])
            self.assertIsNone(actividad.feed(project, 2, "P1")[-1]["actor"])

    def test_reconexion_con_papel_desconocido_espera_la_apertura(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-papel")
        task = dict(task_id="tarea", task_version="t1")
        run = dict(reservation_id="plaza-privada", session_id="s", run_id="llamada")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run, reserved_tokens=80, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run, tokens=0, micros=0, source="adapter")),
        ]

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        # papel de la convocatoria, papel de la plaza y atribución antes de la apertura
        variants = [
            ("papel-historico", None, False), ("papel-historico", "papel-historico", False),
            ("review", "papel-historico", False), ("review", 7, False),
            ("review", None, True), ("review", "review", True),
        ]
        for call, slot, public in variants:
            rows = [
                ("market.publish", "sistema", dict(task, role=call)),
                ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas", role=slot,
                                                 reservation_id="plaza-privada", session_id="s")),
                ("usage.founder", "Atlas", dict(entry=10)),
                ("market.report", "Atlas", dict(task, reservation_id="plaza-privada", tokens=123)),
                ("market.report", "Atlas", dict(task, tokens=123)),
                ("round.initial", "Atlas", dict(proposal="original privado")),
                ("round.initial", "Nara", dict(proposal="original privado")),
                ("round.reveal", "sistema", {}),
                ("usage.founder", "Atlas", dict(entry=11)),
                ("market.report", "Atlas", dict(task, reservation_id="plaza-privada", tokens=0, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data, reason="")
                for n, (kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                self.assertEqual(pk, project.pk)
                return history.filter(sequence__lte=until)

            with (patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                  patch.object(FounderEvent.objects, "filter", ledger)):
                recovered = actividad.feed(project, 10, "P1")
                for cut in range(1, 11):
                    with self.subTest(convocatoria=call, plaza=slot, cut=cut):
                        previous = actividad.feed(project, cut, "P1")
                        panel = actividad.founder_activity(project, cut)
                        self.assertEqual(previous, recovered[:cut])
                        # autor, sin informe, reservado y llamadas medidas
                        usage = (1, 0, 0) if cut == 2 else (0, 80, 0) if cut < 9 else (0, 0, 1)
                        author = "Atlas" if public or cut >= 8 else None
                        self.assertEqual([(a["actor"], a["unreported"], a["reserved"], a["measured_runs"])
                                          for a in panel["authors"]], [(author, *usage)] if cut >= 2 else [])
                        self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                         [(8, "Atlas · Nara")] if cut >= 8 else [])
                        self.assertNotIn("original privado", repr((previous, panel)))
                        if cut < 8 and not public:
                            for private in ("Atlas", "Nara", "plaza-privada", "123"):
                                self.assertNotIn(private, repr((previous, panel)))
                self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                  for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                 ([(4, "Atlas", 123), (5, "Atlas", 123)] if public else []) + [(10, "Atlas", 0)])

    def test_reconexion_atribuye_revision_publica_durante_una_ronda_pendiente(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-mixto")
        proposal = dict(task_id="propuestas", task_version="t1")
        review = dict(task_id="revision", task_version="t1")
        private_run = dict(reservation_id="plaza-privada", session_id="s", run_id="llamada-privada")
        public_run = dict(reservation_id="plaza-revision", session_id="s", run_id="llamada-revision")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(private_run, reserved_tokens=80, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="start", actor_id="Nara",
                            data=dict(public_run, reserved_tokens=70, reserved_micros=1)),
            SimpleNamespace(pk=12, sequence=3, kind="settle", actor_id="Nara",
                            data=dict(public_run, tokens=0, micros=0, source="adapter")),
        ]

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        # convocatoria, plaza y lectura esperada de la revisión
        variants = [
            (dict(role="review"), {}, "publica"),
            (dict(role="review"), dict(role="review"), "publica"),
            ({}, dict(role="review"), "publica"),
            ({}, {}, "sellada"),
            (dict(role="review"), dict(role="papel-historico"), "sellada"),
            # Las restricciones explícitas prevalecen sobre el papel público.
            (dict(role="review"), dict(role="review", phase="proponer"), "sellada"),
            (dict(role="round_proposal"), dict(role="review"), "sellada"),
            (dict(role="review", visible_from=12), dict(role="review"), "oculta"),
        ]
        for restart in ("round.start", "tree.revision"):
            for call, slot, reading in variants:
                rows = [
                    ("market.publish", "sistema", dict(proposal, role="round_proposal")),
                    ("market.publish", "sistema", dict(review, **call)),
                    ("market.reserve", "Atlas", dict(proposal, founder=True, agent_id="Atlas",
                                                     reservation_id="plaza-privada", session_id="s")),
                    ("usage.founder", "Atlas", dict(entry=10)),
                    ("round.start", "sistema", {}),
                    ("round.initial", "Atlas", dict(proposal="original privado")),
                    ("market.reserve", "Nara", dict(review, founder=True, agent_id="Nara",
                                                    reservation_id="plaza-revision", session_id="s", **slot)),
                    ("usage.founder", "Nara", dict(entry=11)),
                    ("market.report", "Nara", dict(review, reservation_id="plaza-revision", tokens=0,
                                                   complete=True)),
                    ("market.report", "Nara", dict(review, tokens=5)),
                    ("usage.founder", "Nara", dict(entry=12)),
                    ("market.report", "Atlas", dict(proposal, tokens=137)),
                    # La ronda se abandona sin apertura.
                    (restart, "sistema", {}),
                    ("market.report", "Nara", dict(review, reservation_id="plaza-revision", tokens=25)),
                    ("market.report", "Atlas", dict(proposal, reservation_id="plaza-privada", tokens=137)),
                    ("market.report", "Atlas", dict(proposal, tokens=137)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id="e", event__question_id="P1", data=data, reason="")
                    for n, (kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    self.assertEqual(pk, project.pk)
                    return history.filter(sequence__lte=until)

                with (patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                      patch.object(FounderEvent.objects, "filter", ledger)):
                    recovered = actividad.feed(project, len(rows), "P1")
                    for cut in range(1, len(rows) + 1):
                        with self.subTest(reinicio=restart, convocatoria=call, plaza=slot, cut=cut):
                            previous = actividad.feed(project, cut, "P1")
                            panel = actividad.founder_activity(project, cut)
                            self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                            self.assertEqual(panel["milestones"], [])
                            # ejecuciones, sin informe, reservado, medido y llamadas medidas
                            own = (0, 1, 0, 0, 0) if cut == 3 else (1, 0, 80, 0, 0)
                            other = ((0, 1, 0, 0, 0) if cut == 7 else
                                     (1, 0, 70, 0, 0) if cut < 11 else (1, 0, 0, 0, 1))
                            expected = [(None, *own)] if cut >= 3 else []
                            if cut >= 7 and reading == "publica":
                                expected.insert(0, ("Nara", *other))
                            elif cut >= 7 and reading == "sellada":
                                expected = [(None, *(a + b for a, b in zip(own, other)))]
                            self.assertEqual([(a["actor"], a["runs"], a["unreported"], a["reserved"],
                                               a["measured"], a["measured_runs"]) for a in panel["authors"]],
                                             expected)
                            hidden = ["Atlas", "plaza-privada", "original privado", "137"]
                            if reading != "publica":
                                hidden += ["Nara", "plaza-revision"]
                            for private in hidden:
                                self.assertNotIn(private, repr((previous, panel)))
                    measured = [(e["orden"], e["actor"], a["valor"]) for e in recovered
                                for a in e.get("apuntes", ()) if a["clase"] == "medida"]
                    # Sin plaza, el informe solo se acredita con el papel de la convocatoria.
                    general = [(10, "Nara", 5)] if call.get("role") == "review" else []
                    with self.subTest(reinicio=restart, convocatoria=call, plaza=slot):
                        self.assertEqual(measured, [(9, "Nara", 0), *general, (14, "Nara", 25)]
                                         if reading == "publica" else [])

    def test_reconexion_entre_rondas_sella_la_nueva_convocatoria(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-dos-rondas")
        first = dict(task_id="ronda-uno", task_version="t1")
        second = dict(task_id="ronda-dos", task_version="t1")
        # Papel explícito, inicio de planificación, sin papel, o sin otra publicación.
        variants = {
            "papel": (second, ("market.publish", "sistema", dict(second, role="round_proposal"))),
            "planificacion": (second, ("market.publish", "sistema", dict(second, planning_start=1))),
            "sin papel": (second, ("market.publish", "sistema", dict(second))),
            "misma tarea": (first, ("project.resume", "sistema", {})),
        }
        run_one = dict(reservation_id="reserva-uno", session_id="s", run_id="llamada-uno")
        run_two = dict(reservation_id="reserva-dos", session_id="s", run_id="llamada-dos")
        entries = [
            SimpleNamespace(pk=10, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run_one, reserved_tokens=80, reserved_micros=1)),
            SimpleNamespace(pk=11, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run_one, tokens=40, micros=0, source="adapter")),
            SimpleNamespace(pk=12, sequence=3, kind="start", actor_id="Nara",
                            data=dict(run_two, reserved_tokens=70, reserved_micros=1)),
            SimpleNamespace(pk=13, sequence=4, kind="settle", actor_id="Nara",
                            data=dict(run_two, tokens=0, micros=0, source="adapter")),
        ]
        # autor, ejecuciones, sin informe, reservado, medido y llamadas medidas
        atlas = ("Atlas", 1, 0, 0, 40, 1)
        expected = {1: [], 2: [(None, 0, 1, 0, 0, 0)], 7: [("Atlas", 1, 0, 80, 0, 0)],
                    8: [atlas], 9: [atlas], 10: [atlas, (None, 0, 1, 0, 0, 0)],
                    16: [atlas, ("Nara", 1, 0, 70, 0, 0)], 17: [atlas, ("Nara", 1, 0, 0, 0, 1)]}
        expected.update({cut: [(None, 1, 0, 80, 0, 0)] for cut in range(3, 7)})
        expected.update({cut: [atlas, (None, 1, 0, 70, 0, 0)] for cut in range(11, 16)})

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        for name, (task, call) in variants.items():
            rows = [
                ("market.publish", "sistema", dict(first, role="round_proposal")),
                ("market.reserve", "Atlas", dict(first, founder=True, agent_id="Atlas",
                                                 reservation_id="reserva-uno", session_id="s")),
                ("usage.founder", "Atlas", dict(entry=10)),
                ("round.start", "sistema", {}),
                ("round.initial", "Atlas", dict(proposal="original privado")),
                ("round.initial", "Nara", dict(proposal="original privado")),
                ("round.reveal", "sistema", {}),
                ("usage.founder", "Atlas", dict(entry=11)),
                call,
                # La segunda ronda recibe la plaza antes de su propio inicio.
                ("market.reserve", "Nara", dict(task, founder=True, agent_id="Nara",
                                                reservation_id="reserva-dos", session_id="s")),
                ("usage.founder", "Nara", dict(entry=12)),
                ("market.report", "Nara", dict(task, tokens=123)),
                ("round.start", "sistema", {}),
                ("round.initial", "Atlas", dict(proposal="original privado")),
                ("round.initial", "Nara", dict(proposal="original privado")),
                ("round.reveal", "sistema", {}),
                ("usage.founder", "Nara", dict(entry=13)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data, reason="")
                for n, (kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                self.assertEqual(pk, project.pk)
                return history.filter(sequence__lte=until)

            with (patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                  patch.object(FounderEvent.objects, "filter", ledger)):
                recovered = actividad.feed(project, 17, "P1")
                for cut in range(1, 18):
                    with self.subTest(convocatoria=name, cut=cut):
                        previous = actividad.feed(project, cut, "P1")
                        panel = actividad.founder_activity(project, cut)
                        self.assertEqual(previous, recovered[:cut])
                        self.assertEqual([(a["actor"], a["runs"], a["unreported"], a["reserved"],
                                           a["measured"], a["measured_runs"]) for a in panel["authors"]],
                                         expected[cut])
                        self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                         [(n, "Atlas · Nara") for n in (7, 16) if n <= cut])
                        for private in ("Atlas", "Nara", "reserva-dos", "original privado", "123"):
                            self.assertNotIn(private, repr(previous[8:]))

    def test_reconexion_sella_plaza_externa_que_reutiliza_tarea_entre_rondas(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        prior = dict(task, reservation_id="anterior")
        current = dict(task, reservation_id="nueva")
        review = dict(task, reservation_id="revision")
        variants = (
            (dict(role="round_proposal"), {}, False),
            (dict(planning_start=1), {}, False),
            (dict(role="round_proposal"), {}, True),
            ({}, dict(phase="proponer"), False),
        )
        for call, slot, republish in variants:
            rows = [
                ("market.publish", "sistema", dict(task, **call)),
                ("market.reserve", "Atlas", dict(prior, founder=True, agent_id="Atlas", **slot)),
                ("round.initial", "Atlas", {}),
                ("round.initial", "Duna", {}),
                ("round.reveal", "sistema", {}),
                ("market.publish", "sistema", task) if republish else ("project.resume", "sistema", {}),
                ("market.reserve", "revisor", dict(review, founder=False, role="review")),
                # Sin papel ni fase, antes del inicio de la segunda ronda.
                ("market.reserve", "externo", dict(current, founder=False, agent_id="externo")),
                ("market.report", "externo", dict(current, tokens=137)),
                ("market.report", "externo", dict(task, tokens=137)),
                ("market.report", "externo", dict(reservation_id="nueva", tokens=137)),
                ("market.report", "revisor", dict(review, tokens=3)),
                ("round.start", "sistema", {}),
                ("round.initial", "externo", dict(proposal="original privado")),
                ("round.initial", "Duna", {}),
                ("market.report", "Atlas", dict(prior, phase="proponer", tokens=19)),
                ("market.report", "externo", dict(prior, tokens=137)),
                ("market.report", "externo", dict(current, tokens=137)),
                ("round.reveal", "sistema", {}),
                ("market.report", "externo", dict(current, tokens=0, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1"):
                    with self.subTest(convocatoria=call, plaza=slot, republicada=republish, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                        self.assertEqual(recovered[6]["actor"], "revisor")
                        self.assertNotIn("externo", repr(recovered[:-1]))
                        self.assertNotIn("original privado", repr(recovered))
                        self.assertNotIn("137", repr(recovered))
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(12, "revisor", 3), (16, "Atlas", 19), (20, "externo", 0)])

    def test_reconexion_reutiliza_tarea_abierta_sin_papel_historico(self):
        from servidor.administracion import actividad

        task = dict(task_id="tarea", task_version="t1")
        prior = dict(task, reservation_id="anterior")
        current = dict(task, reservation_id="nueva")
        rows = [
            ("market.publish", "sistema", task),
            ("round.start", "sistema", {}),
            ("market.reserve", "Atlas", dict(prior, founder=True, agent_id="Atlas")),
            ("round.initial", "Atlas", {}),
            ("round.initial", "Duna", {}),
            ("round.reveal", "sistema", {}),
            # Otra versión y una revisión acreditada conservan su atribución.
            ("market.reserve", "otro", dict(task, task_version="t2", founder=False, reservation_id="otra")),
            ("market.reserve", "revisor", dict(task, role="review", founder=False, reservation_id="rev")),
            ("market.reserve", "externo", dict(current, founder=False, agent_id="externo")),
            ("market.report", "externo", dict(current, tokens=137)),
            ("market.report", "externo", dict(task, tokens=137)),
            ("round.start", "sistema", {}),
            ("market.report", "Atlas", dict(prior, phase="proponer", tokens=19)),
            ("market.report", "externo", dict(reservation_id="nueva", tokens=137)),
            ("round.initial", "externo", {}),
            ("round.initial", "Duna", {}),
            ("round.reveal", "sistema", {}),
            ("market.report", "externo", dict(current, tokens=0, complete=True)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e", event__question_id="P1", data=data)
            for n, (kind, actor, data) in enumerate(rows, 1))
        with patch.object(actividad, "timeline", return_value=history):
            for branch in (None, "P1"):
                recovered = actividad.feed("ficticio", len(rows), branch)
                for cut in range(1, len(rows) + 1):
                    with self.subTest(rama=branch, corte=cut):
                        self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                self.assertEqual([e["actor"] for e in recovered[6:9]], ["otro", "revisor", None])
                self.assertNotIn("externo", repr(recovered[:-1]))
                self.assertNotIn("137", repr(recovered))
                self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                  for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                 [(13, "Atlas", 19), (18, "externo", 0)])

    def test_reconexion_entre_rondas_oculta_informe_de_propuesta_sin_plaza(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-entre-rondas")
        first = dict(task_id="ronda-uno", task_version="t1")
        second = dict(task_id="ronda-dos", task_version="t1")
        for mark in (dict(phase="proponer"), dict(role="round_proposal")):
            for reference in ({}, first, second):
                rows = [
                    ("market.publish", "sistema", dict(first, role="round_proposal")),
                    ("market.reserve", "Atlas", dict(first, founder=True, agent_id="Atlas",
                                                     role="round_proposal", reservation_id="uno")),
                    ("market.reserve", "externo", dict(first, founder=False, agent_id="externo",
                                                       role="round_proposal", reservation_id="externa")),
                    ("round.start", "sistema", {}),
                    ("round.initial", "Atlas", dict(proposal="original privado")),
                    ("round.initial", "Nara", dict(proposal="original privado")),
                    ("round.reveal", "sistema", {}),
                    # Aún no hay reserva ni ronda nueva. Ninguna plaza abierta los acredita.
                    ("market.report", "Nara", dict(reference, tokens=137, complete=True, **mark)),
                    ("market.report", "Nara", dict(mark, reservation_id="futura", tokens=137)),
                    ("market.report", "Nara", dict(mark, reservation_id="uno", tokens=137)),
                    ("market.report", "Nara", dict(mark, reservation_id="externa", tokens=137)),
                    # Los movimientos de las plazas abiertas conservan su autor.
                    ("market.report", "Atlas", dict(first, reservation_id="uno", tokens=0,
                                                    complete=True, **mark)),
                    ("market.report", "externo", dict(first, reservation_id="externa", tokens=1, **mark)),
                    ("market.release", "Atlas", dict(first, reservation_id="uno", **mark)),
                    ("market.reserve", "Nara", dict(second, founder=True, agent_id="Nara",
                                                    role="round_proposal", reservation_id="dos")),
                    ("round.start", "sistema", {}),
                    ("round.initial", "Nara", dict(proposal="original privado")),
                    ("round.initial", "Duna", {}),
                    ("round.reveal", "sistema", {}),
                    ("market.report", "Nara", dict(second, reservation_id="dos", tokens=23, **mark)),
                    # La segunda apertura tampoco identifica una plaza omitida.
                    ("market.report", "Nara", dict(reference, tokens=137, **mark)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id="e", event__question_id="P1", data=data, reason="")
                    for n, (kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    self.assertEqual(pk, project.pk)
                    return history.filter(sequence__lte=until)

                with (patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                      patch.object(FounderEvent.objects, "filter", return_value=Historial())):
                    recovered = actividad.feed(project, len(rows), "P1")
                    for cut in range(1, len(rows) + 1):
                        with self.subTest(marca=mark, referencia=reference, cut=cut):
                            previous = actividad.feed(project, cut, "P1")
                            panel = actividad.founder_activity(project, cut)
                            self.assertEqual(previous, recovered[:cut])
                            self.assertNotIn("137", repr((previous, panel)))
                            self.assertNotIn("original privado", repr((previous, panel)))
                            if cut < 19:
                                self.assertNotIn("Nara", repr((previous, panel["authors"])))
                            authors = ([] if cut < 2 else [None] if cut < 7 else ["Atlas"] if cut < 15
                                       else ["Atlas", None] if cut < 19 else ["Atlas", "Nara"])
                            self.assertEqual([(a["actor"], a["unreported"], a["measured_runs"])
                                              for a in panel["authors"]], [(a, 1, 0) for a in authors])
                    with self.subTest(marca=mark, referencia=reference):
                        for n in (8, 9, 10, 11, 21):
                            self.assertIsNone(recovered[n - 1]["actor"])
                            self.assertNotIn("apuntes", recovered[n - 1])
                        self.assertEqual(recovered[13]["actor"], "Atlas")
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(12, "Atlas", 0), (13, "externo", 1), (20, "Nara", 23)])

    def test_reconexion_valida_la_plaza_y_el_autor_del_informe(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        delayed = dict(task_id="diferida", task_version="t1")
        unknown = dict(task, reservation_id="futura", tokens=137)
        opened = dict(task, reservation_id="externa")
        rows = [
            ("market.publish", "sistema", dict(delayed, visible_from=3)),
            ("market.reserve", "Atlas", dict(delayed, reservation_id="anticipada", founder=True,
                                             agent_id="Atlas")),
            ("project.resume", "sistema", {}),
            ("market.report", "Atlas", dict(delayed, reservation_id="sin-plaza", tokens=137)),
            ("round.start", "sistema", {}),
            ("market.reserve", "Nara", dict(task, reservation_id="abandonada", founder=True,
                                            agent_id="Nara")),
            ("tree.revision", "sistema", {}),
            ("market.report", "Nara", unknown),
            # En este histórico la reserva externa solo identifica al titular por el actor.
            ("market.reserve", "externo", dict(opened, founder=False, role="round_proposal")),
            ("round.initial", "externo", {}),
            ("round.initial", "Duna", {}),
            ("round.reveal", "sistema", {}),
            ("market.report", "Nara", unknown),
            ("market.report", "Nara", dict(opened, tokens=137)),
            ("market.report", "Atlas", dict(opened, phase="proponer", tokens=137)),
            ("market.report", "externo", dict(opened, agent_id="Atlas", tokens=137)),
            ("market.report", "externo", dict(opened, role="round_proposal", tokens=0, complete=True)),
            # La reserva posterior no puede acreditar los informes anteriores.
            ("market.reserve", "externo", dict(task, reservation_id="futura", role="review")),
            ("market.report", "externo", dict(task, reservation_id="futura", tokens=5)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e", event__question_id="P1", data=data)
            for n, (kind, actor, data) in enumerate(rows, 1))
        with patch.object(actividad, "timeline", return_value=history):
            for branch in (None, "P1"):
                recovered = actividad.feed("ficticio", len(rows), branch)
                for cut in range(1, len(rows) + 1):
                    with self.subTest(rama=branch, corte=cut):
                        previous = actividad.feed("ficticio", cut, branch)
                        self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                        for private in ("Atlas", "Nara", "137"):
                            self.assertNotIn(private, repr(previous))
                measured = [(e["orden"], e["actor"], a["valor"]) for e in recovered
                            for a in e.get("apuntes", ()) if a["clase"] == "medida"]
                self.assertEqual(measured, [(17, "externo", 0), (19, "externo", 5)])

    def test_reconexion_informe_ajeno_de_plaza_externa_sin_papel(self):
        from servidor.administracion import actividad

        task = dict(task_id="tarea", task_version="t1")
        lease = dict(reservation_id="clave-privada")
        rows = [
            # Sin papel ni ronda pendiente, la plaza solo consta en el corte.
            ("e1", "market.reserve", "externo", dict(task, founder=False, **lease)),
            # Otro titular, con y sin tarea, identidad, versión y evento contradictorios.
            ("e1", "market.report", "otro", dict(lease, tokens=137, complete=True)),
            ("e1", "market.report", "otro", dict(task, tokens=137, **lease)),
            ("e1", "market.report", "externo", dict(lease, agent_id="otro", tokens=137)),
            ("e1", "market.report", "externo", dict(lease, task_id="tarea", task_version="t2", tokens=137)),
            ("e2", "market.report", "externo", dict(lease, tokens=137)),
            ("e1", "market.report", "externo", dict(lease, tokens=0, complete=True)),
            # Los informes sin plaza conocida conservan su lectura histórica.
            ("e1", "market.report", "otro", dict(task, tokens=3)),
            ("e1", "market.report", "otro", dict(reservation_id="clave-desconocida", tokens=4)),
            ("e1", "round.start", "sistema", {}),
            ("e1", "market.report", "otro", dict(lease, tokens=137)),
            ("e1", "round.reveal", "sistema", {}),
            ("e1", "market.report", "externo", dict(lease, tokens=0, complete=True)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id=event, event__question_id="P1", data=data)
            for n, (event, kind, actor, data) in enumerate(rows, 1))
        with patch.object(actividad, "timeline", return_value=history):
            for branch in (None, "P1"):
                recovered = actividad.feed("ficticio", len(rows), branch)
                for cut in range(1, len(rows) + 1):
                    with self.subTest(rama=branch, corte=cut):
                        self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                self.assertEqual([e["actor"] for e in recovered],
                                 ["externo", *[None] * 5, "externo", "otro", "otro", None, None,
                                  "sistema", "externo"])
                for private in ("137", "clave-"):
                    self.assertNotIn(private, repr(recovered))
                self.assertEqual([(e["orden"], e["actor"], a["clave"], a["valor"], a["completa"])
                                  for e in recovered for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                 [(7, "externo", "tarea:t1", 0, True),
                                  (8, "otro", "tarea:t1:informe-8", 3, False),
                                  (9, "otro", "informe-9", 4, False),
                                  (13, "externo", "tarea:t1", 0, True)])

    def test_reconexion_apertura_no_acredita_informes_ajenos_sin_papel(self):
        from servidor.administracion import actividad

        task = dict(task_id="revision", task_version="t1")
        lease = dict(reservation_id="reserva-privada")
        for identity in ({}, {"agent_id": "externo"}):
            rows = [
                ("round.start", "sistema", {}),
                ("round.reveal", "sistema", {}),
                ("market.reserve", "externo", dict(task, founder=False, **lease, **identity)),
                ("market.report", "otro", dict(lease, tokens=137)),
                ("market.report", "externo", dict(lease, tokens=5)),
                # La medición del titular no habilita el informe mínimo de otro
                # autor, conste la identidad en la reserva o solo en su actor.
                ("market.report", "otro", dict(lease, tokens=137)),
                ("market.report", "otro", dict(lease, tokens=137, complete=True)),
                ("market.report", "externo", dict(lease, agent_id="otro", tokens=137)),
                ("market.report", "externo", dict(lease, task_id="revision", task_version="t2", tokens=137)),
                ("market.report", "otro", dict(task, tokens=137, **lease)),
                ("market.report", "externo", dict(lease, tokens=0, complete=True)),
                ("market.report", "otro", dict(lease, tokens=137)),
                ("market.report", "otro", dict(tokens=3)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            end = len(rows)
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1"):
                    recovered = actividad.feed("ficticio", end, branch)
                    for cut in range(1, end + 1):
                        with self.subTest(identidad=identity, rama=branch, corte=cut):
                            current = actividad.feed("ficticio", cut, branch)
                            self.assertEqual(current, recovered[:cut])
                            self.assertNotIn("reserva-privada", repr(current))
                            reports = [(e["orden"], e["actor"], a["clave"], a["valor"], a["completa"])
                                       for e in current for a in e.get("apuntes", ()) if a["clase"] == "medida"]
                            expected = [(5, "externo", "revision:t1", 5, False),
                                        (end - 2, "externo", "revision:t1", 0, True),
                                        (end, "otro", f"informe-{end}", 3, False)]
                            self.assertEqual(reports, [r for r in expected if r[0] <= cut])
                            if cut > 3 and cut not in (5, end - 2, end):
                                self.assertIsNone(current[-1]["actor"])
                                self.assertNotIn("apuntes", current[-1])

    def test_reconexion_informe_minimo_ajeno_tras_medicion_del_titular(self):
        from servidor.administracion import actividad

        lease = dict(reservation_id="reserva-privada")
        rows = [
            ("round.start", "sistema", {}),
            ("round.reveal", "sistema", {}),
            # Solo el actor de la reserva histórica identifica al titular.
            ("market.reserve", "externo", dict(lease, founder=False, task_id="revision", task_version="t1")),
            ("market.report", "externo", dict(lease, tokens=5)),
            ("market.report", "otro", dict(lease, tokens=137)),
            ("market.report", "externo", dict(lease, tokens=0)),
            ("market.report", "otro", dict(lease, tokens=139)),
            ("market.report", "externo", dict(lease, tokens=0, complete=True)),
            ("market.report", "otro", dict(tokens=3)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e", event__question_id="P1", data=data)
            for n, (kind, actor, data) in enumerate(rows, 1))
        expected = [(4, "externo", "revision:t1", 5, False),
                    (6, "externo", "revision:t1", 0, False),
                    (8, "externo", "revision:t1", 0, True),
                    (9, "otro", "informe-9", 3, False)]
        with patch.object(actividad, "timeline", return_value=history):
            for branch in (None, "P1"):
                recovered = actividad.feed("ficticio", len(rows), branch)
                self.assertEqual([e["orden"] for e in recovered], list(range(1, len(rows) + 1)))
                for cut in range(1, len(rows) + 1):
                    with self.subTest(rama=branch, corte=cut):
                        current = actividad.feed("ficticio", cut, branch)
                        self.assertEqual(current, recovered[:cut])
                        self.assertNotIn("reserva-privada", repr(current))
                        if cut in (5, 7):
                            self.assertIsNone(current[-1]["actor"])
                            self.assertNotIn("apuntes", current[-1])
                        readings = [(e["orden"], e["actor"], a["clave"], a["valor"], a["completa"])
                                    for e in current for a in e.get("apuntes", ()) if a["clase"] == "medida"]
                        self.assertEqual(readings, [row for row in expected if row[0] <= cut])

    def test_reconexion_no_reasigna_una_reserva_externa_duplicada(self):
        from servidor.administracion import actividad

        task = dict(task_id="revision", task_version="t1")
        lease = dict(reservation_id="clave-privada")
        for visible in (1, 4):
            rows = [
                ("P1", "market.publish", "sistema", dict(task, visible_from=visible)),
                ("P1", "market.reserve", "externo", dict(task, founder=False, **lease)),
                ("P1", "market.report", "externo", dict(lease, tokens=5)),
                ("P1", "project.resume", "sistema", {}),
                ("P1", "market.report", "externo", dict(lease, tokens=0, complete=True)),
                ("P2", "market.reserve", "otro", dict(task, founder=False, **lease)),
                ("P2", "market.report", "otro", dict(lease, tokens=137)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=f"evento-{question}", event__question_id=question, data=data)
                for n, (question, kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1", "P2"):
                    with self.subTest(visible=visible, rama=branch):
                        previous = actividad.feed("ficticio", 5, branch)
                        readings = [(e["actor"], a["valor"]) for e in previous
                                    for a in e.get("apuntes", ()) if a["clase"] == "medida"]
                        expected = [("externo", 5), ("externo", 0)] if visible == 1 and branch != "P2" else []
                        self.assertEqual(readings, expected)
                        for cut in (6, 7):
                            with self.assertRaisesRegex(ValueError, "^Reserva duplicada$"):
                                actividad.feed("ficticio", cut, branch)
                        self.assertEqual(actividad.feed("ficticio", 5, branch), previous)

    def test_reconexion_con_informe_tardio_de_plaza_ya_abierta(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-tardio")
        task = dict(task_id="propuestas", task_version="t1")
        prior = dict(task, reservation_id="anterior")
        current = dict(task, reservation_id="actual")
        rows = [
            ("market.publish", "sistema", dict(task, role="round_proposal")),
            ("market.reserve", "Atlas", dict(prior, founder=True, agent_id="Atlas", session_id="s")),
            ("usage.founder", "Atlas", dict(entry=9)),
            ("round.initial", "Atlas", {}),
            ("round.initial", "Duna", {}),
            ("round.reveal", "sistema", {}),
            ("round.start", "sistema", {}),
            ("market.reserve", "Nara", dict(current, founder=True, agent_id="Nara", session_id="s")),
            ("round.initial", "Nara", {}),
            # Solo la plaza abierta acredita este informe. La tarea se reutilizó.
            ("market.report", "Atlas", dict(prior, tokens=17, complete=True)),
            ("market.report", "Nara", dict(current, tokens=137)),
            ("market.report", "Nara", dict(task, tokens=137)),
            ("market.report", "Nara", dict(prior, tokens=137)),
            ("market.report", "Atlas", dict(prior, task_version="t2", tokens=137)),
            # La fase declarada no oculta un informe de la plaza ya abierta.
            ("market.report", "Atlas", dict(prior, phase="proponer", tokens=19)),
            ("usage.founder", "Atlas", dict(entry=10)),
            ("tree.revision", "sistema", {}),
            ("market.report", "Nara", dict(current, tokens=137)),
            ("market.release", "Atlas", dict(reservation_id="anterior")),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e", event__question_id="P1", data=data, reason="")
            for n, (kind, actor, data) in enumerate(rows, 1))
        run = dict(reservation_id="anterior", session_id="s", run_id="intento")
        entries = [
            SimpleNamespace(pk=9, sequence=1, kind="start", actor_id="Atlas",
                            data=dict(run, reserved_tokens=42, reserved_micros=1)),
            SimpleNamespace(pk=10, sequence=2, kind="settle", actor_id="Atlas",
                            data=dict(run, tokens=17, micros=0, source="adapter")),
        ]

        def ledger(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(e for e in entries if e.pk in pk__in and e.kind in kind__in)

        def timeline(pk, *, until=None):
            return history.filter(sequence__lte=until)

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", ledger)):
            recovered = actividad.feed(project, len(rows), "P1")
            for cut in range(1, len(rows) + 1):
                with self.subTest(cut=cut):
                    previous = actividad.feed(project, cut, "P1")
                    panel = actividad.founder_activity(project, cut)
                    self.assertEqual(previous, recovered[:cut])
                    self.assertNotIn("Nara", repr((previous, panel)))
                    self.assertEqual([(m["number"], m["actor"]) for m in panel["milestones"]],
                                     [(6, "Atlas")] if cut >= 6 else [])
                    # Solo el acuse del libro liquida la llamada, nunca el informe.
                    expected = []
                    if cut >= 2:
                        usage = (0, 0, 1) if cut == 2 else (42, 0, 0) if cut < 16 else (0, 17, 0)
                        expected.append(("Atlas" if cut >= 6 else None, *usage))
                    if cut >= 8:
                        expected.append((None, 0, 0, 1))
                    self.assertEqual([(a["actor"], a["reserved"], a["measured"], a["unreported"])
                                      for a in panel["authors"]], expected)
            self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                              for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                             [(10, "Atlas", 17), (15, "Atlas", 19)])
            self.assertNotIn("137", repr(recovered))
            self.assertEqual(recovered[-1]["actor"], "Atlas")

    def test_reconexion_atribuye_propuesta_tardia_durante_la_ronda_siguiente(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="proyecto-propuesta-tardia")
        task = dict(task_id="propuestas", task_version="t1")
        own = dict(task, reservation_id="uno")
        # La ronda siguiente puede reutilizar la tarea, convocarla de nuevo o aplazarla.
        calls = {
            "misma": ("project.resume", "sistema", {}),
            "nueva": ("market.publish", "sistema", dict(task, role="round_proposal")),
            "aplazada": ("market.publish", "sistema", dict(task, role="round_proposal", visible_from=99)),
        }
        for mark in (dict(phase="proponer"), dict(role="round_proposal")):
            for name, call in calls.items():
                rows = [
                    ("market.publish", "sistema", dict(task, role="round_proposal")),
                    ("market.reserve", "Atlas", dict(own, founder=True, agent_id="Atlas")),
                    ("market.reserve", "externo", dict(task, founder=False, agent_id="externo",
                                                       role="round_proposal", reservation_id="externa")),
                    ("round.start", "sistema", {}),
                    ("round.initial", "Atlas", {}),
                    ("round.initial", "Duna", {}),
                    ("round.reveal", "sistema", {}),
                    call,
                    ("round.start", "sistema", {}),
                    ("market.reserve", "Nara", dict(task, founder=True, agent_id="Nara", reservation_id="dos")),
                    ("round.initial", "Nara", {}),
                    # Plaza abierta, con autor, evento y tarea coincidentes.
                    ("market.report", "Atlas", dict(own, tokens=17, **mark)),
                    ("market.report", "externo", dict(task, reservation_id="externa", tokens=0,
                                                      complete=True, **mark)),
                    ("market.release", "Atlas", dict(own, **mark)),
                    # Sin plaza, con otro titular, sellada, contradictoria o desconocida.
                    ("market.report", "Nara", dict(task, tokens=137, **mark)),
                    ("market.report", "Nara", dict(own, tokens=137, **mark)),
                    ("market.report", "Nara", dict(task, reservation_id="dos", tokens=137, **mark)),
                    ("market.report", "Atlas", dict(own, agent_id="Nara", tokens=137, **mark)),
                    ("market.report", "Atlas", dict(own, task_version="t2", tokens=137, **mark)),
                    ("market.release", "Nara", dict(own, **mark)),
                    ("market.report", "Nara", dict(task, reservation_id="futura", tokens=137, **mark)),
                    # El último movimiento cita la plaza desde otro evento.
                    ("market.report", "Atlas", dict(own, tokens=137, **mark)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id="otro" if n == len(rows) else "e", event__question_id="P1", data=data, reason="")
                    for n, (kind, actor, data) in enumerate(rows, 1))

                def timeline(pk, *, until=None):
                    self.assertEqual(pk, project.pk)
                    return history.filter(sequence__lte=until)

                with (patch.object(actividad, "timeline", timeline),
                      patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
                      patch.object(FounderEvent.objects, "filter", return_value=Historial())):
                    recovered = actividad.feed(project, len(rows), "P1")
                    for cut in range(1, len(rows) + 1):
                        with self.subTest(marca=mark, convocatoria=name, cut=cut):
                            previous = actividad.feed(project, cut, "P1")
                            panel = actividad.founder_activity(project, cut)
                            self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                            for private in ("Nara", "137"):
                                self.assertNotIn(private, repr((previous, panel)))
                            authors = [] if cut < 2 else [None] if cut < 7 else ["Atlas"]
                            if cut >= 10 and name != "aplazada":
                                authors.append(None)
                            self.assertEqual([(a["actor"], a["unreported"], a["measured_runs"])
                                              for a in panel["authors"]], [(a, 1, 0) for a in authors])
                    with self.subTest(marca=mark, convocatoria=name):
                        late = {e["orden"]: e["actor"] for e in recovered if e["orden"] > 11}
                        expected = dict.fromkeys(range(15, 23))
                        expected.update({12: "Atlas", 13: "externo", 14: "Atlas"})
                        if name == "aplazada":
                            # La visibilidad diferida de la tarea sigue prevaleciendo.
                            expected = {19: None, 22: None}
                        self.assertEqual(late, expected)
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [] if name == "aplazada" else [(12, "Atlas", 17), (13, "externo", 0)])

    def test_reconexion_entre_rondas_exige_titular_y_respeta_tarea_omitida(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        for mark in (dict(phase="proponer"), dict(role="round_proposal")):
            own = dict(mark, reservation_id="fundadora")
            other = dict(mark, reservation_id="externa")
            rows = [
                ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas", **own)),
                ("market.reserve", "externo", dict(task, founder=False, **other)),
                ("round.initial", "Atlas", {}),
                ("round.initial", "Duna", {}),
                ("round.reveal", "sistema", {}),
                # La apertura de la plaza no acredita a otro titular entre rondas.
                ("market.renew", "Nara", own),
                ("market.renew", "Atlas", dict(own, agent_id="Nara")),
                ("market.renew", "Atlas", own),
                # La misma tarea se convoca de nuevo con visibilidad diferida.
                ("market.publish", "sistema", dict(task, visible_from=13, **mark)),
                ("market.report", "Atlas", dict(own, tokens=137)),
                ("market.report", "externo", dict(other, tokens=137)),
                ("round.start", "sistema", {}),
                ("project.resume", "sistema", {}),
                ("market.report", "Atlas", dict(own, tokens=0, complete=True)),
                ("market.report", "externo", dict(other, tokens=5)),
                ("market.report", "Nara", dict(mark, tokens=137)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1"):
                    with self.subTest(marca=mark, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed("ficticio", cut, branch),
                                             [e for e in recovered if e["orden"] <= cut])
                        actors = {e["orden"]: e["actor"] for e in recovered if e["orden"] >= 6}
                        self.assertEqual(actors, {6: None, 7: None, 8: "Atlas", 12: None, 13: "sistema",
                                                  14: "Atlas", 15: "externo", 16: None})
                        self.assertEqual([(e["orden"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(14, 0), (15, 5)])

    def test_reconexion_renovacion_sin_papel_exige_titular(self):
        from servidor.administracion import actividad

        external = dict(reservation_id="privada-externa")
        original = dict(reservation_id="privada-original")
        rows = [
            ("market.reserve", "externo", dict(external, founder=False)),
            ("market.renew", "visitante", external),
            ("market.renew", "externo", dict(external, agent_id="visitante")),
            ("market.renew", "externo", external),
            ("market.reserve", "Atlas", dict(original, founder=True, agent_id="Atlas",
                                              role="round_proposal")),
            ("round.initial", "Atlas", original),
            ("round.initial", "Duna", {}),
            ("round.reveal", "sistema", {}),
            ("round.start", "sistema", {}),
            ("round.initial", "Nara", {}),
            # La apertura anterior solo acredita al titular de aquella plaza.
            ("market.renew", "Nara", original),
            ("market.renew", "Atlas", dict(original, agent_id="Nara")),
            ("market.renew", "Atlas", original),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e", event__question_id="P1", data=data)
            for n, (kind, actor, data) in enumerate(rows, 1))
        with patch.object(actividad, "timeline", return_value=history):
            for branch in (None, "P1"):
                recovered = actividad.feed("ficticio", len(rows), branch)
                for cut in range(1, len(rows) + 1):
                    with self.subTest(rama=branch, corte=cut):
                        self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                renewals = recovered[1:4] + recovered[10:13]
                self.assertEqual([e["actor"] for e in renewals],
                                 [None, None, "externo", None, None, "Atlas"])
                self.assertFalse(any("apuntes" in e for e in renewals))
                for private in ("visitante", "Nara", "privada-"):
                    self.assertNotIn(private, repr(recovered))

    def test_reconexion_solo_retira_la_plaza_de_la_rama_correcta(self):
        import json
        from servidor.administracion import actividad

        task = dict(task_id="compartida", task_version="t1")
        first = dict(reservation_id="privada-uno")
        second = dict(reservation_id="privada-dos")
        rows = [
            ("P1", "market.reserve", "Atlas", dict(task, **first, founder=True, agent_id="Atlas",
                                                    role="round_proposal")),
            ("P2", "market.reserve", "externo", dict(task, **second, founder=False)),
            # Ni el titular ni el sistema pueden retirar una plaza desde otra rama.
            ("P2", "market.release", "Atlas", dict(task, **first)),
            ("P1", "market.expire", "sistema", second),
            # En la rama de origen tampoco valen otra versión o un titular ajeno.
            ("P1", "market.release", "Atlas", dict(task, **first, task_version="t2")),
            ("P2", "market.release", "visitante", second),
            ("P1", "market.release", "Atlas", dict(first, agent_id="Nara")),
            ("P2", "market.expire", "sistema", dict(second, agent_id="visitante")),
            ("P2", "market.expire", "sistema", dict(task, **second, task_version="t2")),
            # La liberación sigue siendo privada. El vencimiento lo registra el sistema.
            ("P1", "market.release", "Atlas", first),
            ("P2", "market.expire", "sistema", dict(task, **second, agent_id="externo")),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="evento-" + question, event__question_id=question, data=data)
            for n, (question, kind, actor, data) in enumerate(rows, 1))
        views = []
        with patch.object(actividad, "timeline", return_value=history):
            for branch in (None, "P1", "P2"):
                recovered = actividad.feed("ficticio", len(rows), branch)
                views.append((branch, recovered))
                for cut in range(1, len(rows) + 1):
                    with self.subTest(rama=branch, corte=cut):
                        self.assertEqual(actividad.feed("ficticio", cut, branch),
                                         [e for e in recovered if e["orden"] <= cut])
                for private in ("Atlas", "Nara", "visitante", "privada-"):
                    self.assertNotIn(private, repr(recovered))
        events = views[0][1]
        self.assertEqual([e["orden"] for e in events], list(range(1, len(rows) + 1)))
        for event in events[2:9]:
            self.assertIsNone(event["actor"])
            self.assertNotIn("apuntes", event)
        self.assertIsNone(events[9]["actor"])
        self.assertEqual(events[10]["actor"], "sistema")

        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
const proyecto = "ficticio";
for (const [rama, eventos] of JSON.parse(require("node:fs").readFileSync(0, "utf8"))) {
    let previo = null;
    for (let corte = 1; corte <= 11; corte++) {
        const hasta = eventos.filter(e => e.orden <= corte);
        const nuevo = eventos.filter(e => e.orden === corte);
        const foto = api.instantanea(proyecto, corte, hasta, rama).resolver(proyecto, null, previo);
        const esperado = [];
        if (rama !== "P2" && corte < 10) esperado.push("plaza-1");
        if (rama !== "P1" && corte >= 2 && corte < 11) esperado.push("plaza-2");
        assert.deepEqual(foto.reservas.map(r => r.clave), esperado);
        if (previo) {
            const tramo = api.continuacion(proyecto, corte - 1, corte, nuevo, rama);
            assert.deepEqual(tramo.resolver(proyecto, corte - 1, previo), foto);
        }
        previo = foto;
    }
}
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True, text=True,
                              timeout=15, input=json.dumps(views))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_reconexion_bajas_cruzadas_sin_evento_y_con_sesion_o_plaza_ajena(self):
        import json
        from servidor.administracion import actividad

        task = dict(task_id="compartida", task_version="t1", slot_id="privado-slot",
                    founder=True, role="round_proposal")
        first = dict(reservation_id="privado-uno", session_id="privado-a")
        second = dict(reservation_id="privado-dos", session_id="privado-b")
        # El historial conserva las preguntas pero carece de claves de evento.
        rows = [
            ("P1", "market.reserve", "Atlas", dict(task, **first)),
            ("P2", "market.reserve", "Nara", dict(task, **second)),
            ("P2", "market.release", "Atlas", first),
            ("P1", "market.expire", "sistema", second),
            ("P1", "market.release", "Atlas", dict(first, session_id=second["session_id"])),
            ("P2", "market.expire", "sistema", dict(second, slot_id="privado-otro")),
            ("P1", "market.release", "Atlas", first),
            ("P2", "market.expire", "sistema", dict(reservation_id=second["reservation_id"])),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id=None, event__question_id=question, data=data)
            for n, (question, kind, actor, data) in enumerate(rows, 1))
        views = []
        with patch.object(actividad, "timeline", return_value=history):
            for branch in (None, "P1", "P2"):
                snapshots = {cut: actividad.feed("ficticio", cut, branch) for cut in (2, 6, 7, 8)}
                for event in snapshots[6]:
                    self.assertIsNone(event["actor"])
                    if event["orden"] > 2:
                        self.assertNotIn("apuntes", event)
                for secret in ("Atlas", "Nara", "privado-"):
                    self.assertNotIn(secret, repr(snapshots))
                views.append((branch, snapshots))

        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
const vistas = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const p = "ficticio";
async function reconectar([rama, fotos]) {
    const foto = corte => api.instantanea(p, corte, fotos[corte], rama);
    const cortes = [6, 7, 8], lecturas = [];
    let visible;
    const sondeo = api.crearSondeo({
        reloj: {setTimeout: () => 1, clearTimeout: () => {}},
        publicar: datos => { visible = datos; },
        transporte: ({desde, signal}) => {
            lecturas.push({desde, signal});
            if (lecturas.length === 1) return new Promise(() => {});
            const corte = cortes.shift();
            return Promise.resolve(api.continuacion(p, desde, corte,
                fotos[corte].filter(e => e.orden > desde), rama));
        }
    });
    sondeo.seleccionar(p, null, foto(2));
    sondeo.desconectar();
    assert.equal(visible.estado, "desconectado");
    assert.equal(lecturas[0].signal.aborted, true);
    for (const corte of [6, 7, 8]) {
        const previo = visible.resumen;
        sondeo.actualizar();
        await new Promise(resolve => setImmediate(resolve));
        assert.equal(visible.estado, "vivo");
        assert.deepEqual(visible.resumen, foto(corte).resolver(p, null, previo));
        const esperadas = [];
        if (rama !== "P2" && corte < 7) esperadas.push("plaza-1");
        if (rama !== "P1" && corte < 8) esperadas.push("plaza-2");
        assert.deepEqual(visible.resumen.reservas.map(r => r.clave), esperadas);
    }
    assert.deepEqual(lecturas.map(l => l.desde), [2, 2, 6, 7]);
    sondeo.detener();
}
Promise.all(vistas.map(reconectar)).catch(error => { console.error(error); process.exitCode = 1; });
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True, text=True,
                              timeout=15, input=json.dumps(views))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_reconexion_baja_privada_valida_retira_solo_su_plaza(self):
        from servidor.administracion import actividad

        task = dict(task_id="compartida", task_version="t1")
        first = dict(reservation_id="privada-uno")
        second = dict(reservation_id="privada-dos")

        def apply(state, events):
            state = set(state)
            for event in events:
                for entry in event.get("apuntes", ()):
                    if entry["clase"] == "reserva":
                        (state.discard if entry.get("retirar") else state.add)(entry["clave"])
            return state

        # La plaza sigue sellada al cerrarse, también si lo registra el sistema.
        for kind, actor, data in (("market.release", "Atlas", first), ("market.expire", "sistema", first),
                                  ("market.expire", "sistema", dict(first, agent_id="Atlas"))):
            rows = [
                ("P1", "market.reserve", "Atlas", dict(task, **first, founder=True, agent_id="Atlas",
                                                        role="round_proposal")),
                ("P2", "market.reserve", "externo", dict(task, **second, founder=False)),
                # La misma baja desde otra rama precede a la legítima.
                ("P2", kind, actor, data),
                ("P1", kind, actor, data),
                ("P2", "market.release", "externo", second),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=movement, actor_id=author, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="evento-" + question, event__question_id=question, data=values)
                for n, (question, movement, author, values) in enumerate(rows, 1))
            live = [{"plaza-1"}, {"plaza-1", "plaza-2"}, {"plaza-1", "plaza-2"}, {"plaza-2"}, set()]
            own = {None: {"plaza-1", "plaza-2"}, "P1": {"plaza-1"}, "P2": {"plaza-2"}}
            with patch.object(actividad, "timeline", return_value=history):
                for branch, visible in own.items():
                    recovered = actividad.feed("ficticio", len(rows), branch)
                    for cut, expected in enumerate(live, 1):
                        with self.subTest(baja=kind, datos=data, rama=branch, corte=cut):
                            snapshot = actividad.feed("ficticio", cut, branch)
                            self.assertEqual(snapshot, [e for e in recovered if e["orden"] <= cut])
                            state = apply((), snapshot)
                            self.assertEqual(state, expected & visible)
                            # Continuar desde cualquier corte llega al mismo saldo.
                            for later in range(cut, len(rows) + 1):
                                tail = [e for e in recovered if cut < e["orden"] <= later]
                                self.assertEqual(apply(state, tail), live[later - 1] & visible)
                    for event in recovered:
                        if event["orden"] in (3, 4):
                            self.assertIsNone(event["actor"])
                    for private in ("Atlas", "privada-"):
                        self.assertNotIn(private, repr(recovered))

    def test_reconexion_conserva_mediciones_que_omiten_la_tarea(self):
        import json
        from servidor.administracion import actividad

        one = dict(task_id="uno", task_version="t1")
        two = dict(task_id="dos", task_version="t1")
        three = dict(task_id="tres", task_version="t1")
        a, b, c, d, e, f = (dict(reservation_id=f"privada-{letter}") for letter in "abcdef")
        unknown = dict(reservation_id="privada-ajena")
        rows = [
            ("market.reserve", "Atlas", dict(one, founder=True, agent_id="Atlas", role="round_proposal", **a)),
            ("market.reserve", "Nara", dict(two, founder=True, agent_id="Nara", role="round_proposal", **b)),
            # Otra plaza de la misma tarea y dos históricas sin tarea.
            ("market.reserve", "revisor", dict(two, founder=False, role="review", **c)),
            ("market.reserve", "externo", dict(d, founder=False)),
            ("market.reserve", "otro", dict(e, founder=False)),
            ("round.initial", "Atlas", {}),
            ("round.initial", "Nara", {}),
            ("round.reveal", "sistema", {}),
            ("market.report", "Atlas", dict(a, tokens=17)),
            ("market.report", "Nara", dict(b, tokens=0, complete=True)),
            ("market.report", "revisor", dict(c, tokens=5)),
            ("market.release", "externo", d),
            ("market.report", "externo", dict(d, tokens=3)),
            ("market.report", "otro", dict(e, tokens=0, complete=True)),
            ("market.reserve", "libre", dict(three, founder=False, **f)),
            ("market.report", "libre", dict(f, tokens=9)),
            # Citar una plaza ajena no permite sustituir su medición.
            ("market.report", "visitante", dict(f, tokens=8)),
            ("market.report", "visitante", dict(tokens=2)),
            ("market.report", "visitante", dict(tokens=4)),
            ("market.report", "visitante", dict(unknown, tokens=6)),
            ("market.report", "visitante", dict(unknown, tokens=7)),
            # Las revisiones de una plaza sí sustituyen a la lectura anterior.
            ("market.report", "Atlas", dict(a, tokens=19)),
            ("market.report", "Atlas", dict(one, tokens=21, complete=True, **a)),
        ]
        expected = {
            "uno:t1": 21, "dos:t1": 0, "dos:t1:plaza-3": 5, "plaza-4": 3, "plaza-5": 0, "tres:t1": 9,
            "informe-18": 2, "informe-19": 4, "informe-20": 7,
        }
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e", event__question_id="P1", data=data)
            for n, (kind, actor, data) in enumerate(rows, 1))
        with patch.object(actividad, "timeline", return_value=history):
            recovered = actividad.feed("ficticio", len(rows), "P1")
            for cut in range(1, len(rows) + 1):
                with self.subTest(corte=cut):
                    self.assertEqual(actividad.feed("ficticio", cut, "P1"), recovered[:cut])
        # El informe ajeno queda anónimo y sin medición, sin perder el movimiento.
        foreign = recovered[16]
        self.assertEqual(foreign["orden"], 17)
        self.assertIsNone(foreign["actor"])
        self.assertNotIn("apuntes", foreign)
        self.assertNotIn("privada", repr(recovered))
        for private in ("Atlas", "Nara", "uno", "dos"):
            self.assertNotIn(private, repr(recovered[:7]))

        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
const {eventos, esperado} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const p = "ficticio", fin = eventos.length;
const lecturas = r => Object.fromEntries([...r.medidas, ...r.incompletas].map(d => [d.clave, d.valor]));
const previo = api.instantanea(p, 10, eventos.slice(0, 10), "P1").resolver(p, null, null);
assert.deepEqual(lecturas(previo), {"uno:t1": 17, "dos:t1": 0});
const recuperado = api.instantanea(p, fin, eventos, "P1").resolver(p, null, previo);
const continuado = api.continuacion(p, 10, fin, eventos.slice(10), "P1").resolver(p, 10, previo);
// Al llegar al informe ajeno, las lecturas no cambian y el actor queda anónimo.
const antes = api.continuacion(p, 10, 16, eventos.slice(10, 16), "P1").resolver(p, 10, previo);
for (const ajeno of [
    api.instantanea(p, 17, eventos.slice(0, 17), "P1").resolver(p, null, antes),
    api.continuacion(p, 16, 17, eventos.slice(16, 17), "P1").resolver(p, 16, antes)
]) {
    assert.equal(ajeno.corte, 17);
    assert.equal(ajeno.actor, null);
    assert.deepEqual(lecturas(ajeno), lecturas(antes));
}
for (const resumen of [recuperado, continuado]) {
    assert.deepEqual(lecturas(resumen), esperado);
    assert.match(api.presentar({estado: "vivo", resumen}, "es").medidas, /Medición 0 tokens/);
    assert.match(api.presentar({estado: "vivo", resumen}, "en").medidas, /Measured 0 tokens/);
}
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True, text=True, timeout=15,
                              input=json.dumps(dict(eventos=recovered, esperado=expected)))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_reconexion_sin_tarea_no_anticipa_una_convocatoria_aplazada(self):
        from servidor.administracion import actividad

        task = dict(task_id="aplazada", task_version="t1")
        rows = [
            ("market.reserve", "externo", dict(task, founder=False, reservation_id="privada")),
            ("market.publish", "sistema", dict(task, visible_from=5)),
            ("market.report", "externo", dict(reservation_id="privada", tokens=137)),
            ("project.resume", "sistema", {}),
            ("project.resume", "sistema", {}),
            ("market.report", "externo", dict(reservation_id="privada", tokens=0, complete=True)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e", event__question_id="P1", data=data)
            for n, (kind, actor, data) in enumerate(rows, 1))
        with patch.object(actividad, "timeline", return_value=history):
            recovered = actividad.feed("ficticio", len(rows), "P1")
            for cut in range(1, len(rows) + 1):
                previous = actividad.feed("ficticio", cut, "P1")
                self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                if cut < 5:
                    self.assertNotIn("aplazada", repr(previous))
        self.assertEqual([e["orden"] for e in recovered], [1, 4, 5, 6])
        self.assertNotIn("137", repr(recovered))
        measure, = recovered[-1]["apuntes"]
        self.assertEqual((measure["clave"], measure["valor"]), ("aplazada:t1", 0))

    def test_reconexion_con_tarea_contradictoria_no_anticipa_una_convocatoria_aplazada(self):
        from servidor.administracion import actividad

        lease = dict(reservation_id="privada")
        named = dict(task_id="aplazada")
        # Evento y tarea que declara el informe anticipado junto a la plaza.
        declared = [("e", {}), ("e", named), ("e", dict(named, task_version="")),
                    ("e", dict(named, task_version=True)), ("e", dict(named, task_version="t2")),
                    ("e", dict(task_id="ajena", task_version="t1")), ("e", dict(task_version="t1")),
                    ("otro", {}), ("otro", dict(named, task_version="t1"))]
        # La convocatoria histórica también puede carecer de versión fiable.
        for version, key in (("t1", "aplazada:t1"), ("", "plaza-1")):
            task = dict(named, task_version=version)
            for event, reference in declared:
                rows = [
                    ("e", "market.reserve", "externo", dict(task, founder=False, **lease)),
                    ("e", "market.publish", "sistema", dict(task, visible_from=7)),
                    (event, "market.report", "externo", dict(reference, tokens=137, **lease)),
                    # La restricción de la tarea declarada se conserva.
                    ("e", "market.report", "externo", dict(task, tokens=137, **lease)),
                    ("e", "market.report", "externo", dict(named, task_version="", tokens=137)),
                    # Otra tarea sin versión no hereda el aplazamiento.
                    ("e", "market.report", "externo", dict(task_id="otra", task_version="", tokens=2)),
                    ("e", "project.resume", "sistema", {}),
                    ("e", "market.report", "externo", dict(lease, tokens=0, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id=origin, event__question_id="P1", data=data)
                    for n, (origin, kind, actor, data) in enumerate(rows, 1))
                with patch.object(actividad, "timeline", return_value=history):
                    for branch in (None, "P1"):
                        with self.subTest(version=version, evento=event, informe=reference, rama=branch):
                            recovered = actividad.feed("ficticio", len(rows), branch)
                            for cut in range(1, len(rows) + 1):
                                previous = actividad.feed("ficticio", cut, branch)
                                self.assertEqual(previous, [e for e in recovered if e["orden"] <= cut])
                                if cut < 7:
                                    self.assertNotIn("aplazada", repr(previous))
                            self.assertEqual([e["orden"] for e in recovered], [1, 6, 7, 8])
                            for private in ("137", "privada"):
                                self.assertNotIn(private, repr(recovered))
                            self.assertEqual([(e["orden"], e["actor"], a["clave"], a["valor"]) for e in recovered
                                              for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                             [(6, "externo", "otra:", 2), (8, "externo", key, 0)])

    def test_reconexion_aplica_ambos_aplazamientos_con_versiones_parciales(self):
        from servidor.administracion import actividad
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        partial = dict(task_id="aplazada")
        full = dict(partial, task_version="t1")
        other = dict(task_id="otra", task_version="t1")
        lease = dict(reservation_id="privada")
        # La versión puede faltar en la plaza, la convocatoria o el informe.
        for slot, call, report in (
            (partial, full, {}),
            (dict(partial, task_version=""), full, other),
            (full, partial, {}),
            (other, full, partial),
            (other, full, dict(partial, task_version="")),
        ):
            rows = [
                ("market.reserve", "externo", dict(slot, founder=False, **lease)),
                ("market.publish", "sistema", dict(call, visible_from=8)),
                ("market.report", "externo", dict(report, tokens=137, **lease)),
                ("market.renew", "externo", dict(report, **lease)),
                ("market.release", "externo", dict(report, **lease)),
                ("market.expire", "externo", dict(report, **lease)),
                ("market.report", "otro", dict(other, tokens=3)),
                ("project.resume", "sistema", {}),
                ("market.report", "externo", dict(lease, tokens=0, complete=True)),
                # Una plaza nueva tras otra convocatoria aplazada queda fuera
                # incluso al alcanzar el segundo corte de visibilidad.
                ("market.publish", "sistema", dict(call, visible_from=12)),
                ("market.reserve", "Atlas", dict(partial, role="review", founder=True,
                                                 agent_id="Atlas", reservation_id="anticipada")),
                ("project.resume", "sistema", {}),
                ("market.report", "Atlas", dict(full, tokens=137)),
                ("market.report", "otro", dict(other, tokens=4, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))

            def timeline(pk, *, until=None):
                return history.filter(sequence__lte=until)

            with (patch.object(actividad, "timeline", timeline),
                  patch.object(FounderEvent, "owns_identity", {"Atlas"}.__contains__),
                  self.subTest(plaza=slot, convocatoria=call, informe=report)):
                for branch in (None, "P1"):
                    recovered = actividad.feed(project, len(rows), branch)
                    for cut in range(1, len(rows) + 1):
                        self.assertEqual(actividad.feed(project, cut, branch),
                                         [e for e in recovered if e["orden"] <= cut])
                        self.assertEqual(actividad.founder_activity(project, cut)["authors"], [])
                    self.assertEqual([e["orden"] for e in recovered], [1, 7, 8, 9, 12, 13, 14])
                    self.assertIsNone(recovered[-2]["actor"])
                    self.assertNotIn("137", repr(recovered))
                    self.assertEqual([(e["actor"], a["valor"]) for e in recovered
                                      for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                     [("otro", 3), ("externo", 0), ("otro", 4)])

    def test_reconexion_sella_plaza_externa_incompleta_entre_rondas(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        prior = dict(task, reservation_id="privada-anterior")
        for current in (task, dict(task_id="propuestas", reservation_id="privada-nueva"),
                        dict(task, task_version="", reservation_id="privada-nueva"),
                        dict(reservation_id="privada-nueva")):
            rows = [
                ("market.reserve", "Atlas", dict(prior, founder=True, role="round_proposal")),
                ("round.initial", "Atlas", {}),
                ("round.initial", "Duna", {}),
                ("round.reveal", "sistema", {}),
                ("market.reserve", "externo", dict(current, founder=False)),
                ("market.report", "externo", dict(current, tokens=137)),
                ("market.report", "externo", dict(task, tokens=137)),
                ("round.start", "sistema", {}),
                ("market.report", "Atlas", dict(reservation_id="privada-anterior", tokens=0)),
                ("round.reveal", "sistema", {}),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                for branch in (None, "P1"):
                    with self.subTest(plaza=current, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                        self.assertNotIn("externo", repr(recovered))
                        self.assertNotIn("privada", repr(recovered))
                        self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(9, "Atlas", 0)])

    def test_reconexion_sella_plaza_externa_sin_tarea_hasta_su_apertura(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        lease = dict(founder=True, agent_id="Atlas", role="round_proposal", reservation_id="privada-anterior")
        new = dict(reservation_id="privada-nueva")
        review = dict(reservation_id="privada-revision")
        deposit = ("e", "round.initial", "Atlas", {})
        independent = ("e", "round.initial", "Duna", {})
        reveal = ("e", "round.reveal", "sistema", {})
        revision = ("e", "tree.revision", "sistema", {})

        def historial(rows):
            return Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id=event, event__question_id="P1", data=data)
                for n, (event, kind, actor, data) in enumerate(rows, 1))

        antecedents = {
            "ronda abierta": [("e", "market.reserve", "Atlas", dict(task, **lease)), deposit, independent, reveal],
            "ronda abierta sin tarea": [("e", "market.reserve", "Atlas", lease), deposit, independent, reveal],
            "ronda abierta y pregunta revisada": [
                ("e", "market.reserve", "Atlas", lease), deposit, independent, reveal, revision],
            "plaza abandonada sin inicio": [("e", "market.reserve", "Atlas", lease), revision],
            "solo convocatoria": [("e", "market.publish", "sistema", dict(task, role="round_proposal"))],
        }
        for name, prior in antecedents.items():
            rows = [
                *prior,
                # Solo declara la plaza y que no pertenece a un fundador.
                ("e", "market.reserve", "externo", dict(new, founder=False)),
                ("e", "market.reserve", "revisor", dict(review, founder=False, role="review")),
                ("e", "market.report", "externo", dict(new, tokens=137, complete=True)),
                ("e", "market.report", "externo", dict(tokens=137)),
                ("e", "market.report", "revisor", dict(review, tokens=3)),
                ("e", "round.start", "sistema", {}),
                ("e", "round.initial", "externo", dict(proposal="original privado")),
                independent,
                ("e", "market.report", "externo", dict(new, tokens=137)),
                reveal,
                ("e", "market.report", "externo", dict(new, tokens=0, complete=True)),
            ]
            first = len(prior) + 1
            with patch.object(actividad, "timeline", return_value=historial(rows)):
                for branch in (None, "P1"):
                    with self.subTest(antecedente=name, rama=branch):
                        recovered = actividad.feed("ficticio", len(rows), branch)
                        for cut in range(1, len(rows) + 1):
                            self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                        self.assertNotIn("externo", repr(recovered[:-1]))
                        for private in ("137", "privada", "original privado"):
                            self.assertNotIn(private, repr(recovered))
                        self.assertEqual(recovered[first]["actor"], "revisor")
                        self.assertEqual([(e["orden"], e["actor"], a["clave"], a["valor"]) for e in recovered
                                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                         [(first + 4, "revisor", f"plaza-{first + 1}", 3),
                                          (len(rows), "externo", f"plaza-{first}", 0)])

        # La ronda de otro evento no retira una atribución ya pública.
        rows = [("otro", "round.initial", "Atlas", {}), ("otro", "round.initial", "Duna", {}),
                ("otro", "round.reveal", "sistema", {}),
                ("e", "market.reserve", "externo", dict(new, founder=False)),
                ("e", "market.report", "externo", dict(new, tokens=0, complete=True))]
        with patch.object(actividad, "timeline", return_value=historial(rows)):
            recovered = actividad.feed("ficticio", len(rows), "P1")
        self.assertEqual([e["actor"] for e in recovered[3:]], ["externo", "externo"])
        self.assertEqual(recovered[-1]["apuntes"][0]["valor"], 0)

    def test_reconexion_conserva_antecedentes_sin_version_entre_rondas(self):
        from servidor.administracion import actividad

        partial = dict(task_id="propuestas")
        blank = dict(partial, task_version="")
        full = dict(partial, task_version="t1")
        lease = dict(founder=True, agent_id="Atlas", role="round_proposal", reservation_id="privada-anterior")
        new = dict(reservation_id="privada-nueva")
        review = dict(reservation_id="privada-revision")
        deposit = ("round.initial", "Atlas", {})
        independent = ("round.initial", "Duna", {})
        reveal = ("round.reveal", "sistema", {})

        def opened(task):
            return [("market.reserve", "Atlas", dict(task, **lease)), deposit, independent, reveal]

        antecedents = {
            "ronda abierta sin version": (opened(partial), (partial, blank, full)),
            "ronda abierta con version vacia": (opened(blank), (partial, blank, full)),
            "ronda abierta sin tarea": (opened({}), (partial, blank)),
            "plaza abandonada": ([("market.reserve", "Atlas", dict(partial, **lease)),
                                  ("tree.revision", "sistema", {})], (partial, blank, full)),
            "solo convocatoria": ([("market.publish", "sistema", dict(partial, role="round_proposal"))],
                                  (partial, blank, full)),
        }
        for name, (prior, currents) in antecedents.items():
            for current in currents:
                rows = [
                    *prior,
                    # Otra tarea bien identificada conserva su atribución.
                    ("market.reserve", "otro", dict(task_id="ajena", task_version="t1", founder=False,
                                                    reservation_id="privada-ajena")),
                    ("market.reserve", "externo", dict(current, founder=False, **new)),
                    ("market.reserve", "revisor", dict(current, founder=False, role="review", **review)),
                    # El informe solo cita la plaza, o repite su tarea.
                    ("market.report", "externo", dict(new, tokens=137, complete=True)),
                    ("market.report", "externo", dict(current, tokens=137, **new)),
                    ("market.report", "revisor", dict(review, tokens=3)),
                    ("round.start", "sistema", {}),
                    ("round.initial", "externo", dict(proposal="original privado")),
                    ("round.initial", "Duna", {}),
                    ("market.report", "externo", dict(new, tokens=137)),
                    reveal,
                    ("market.report", "externo", dict(new, tokens=0, complete=True)),
                ]
                other = len(prior)
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id="e", event__question_id="P1", data=data)
                    for n, (kind, actor, data) in enumerate(rows, 1))
                with patch.object(actividad, "timeline", return_value=history):
                    for branch in (None, "P1"):
                        with self.subTest(antecedente=name, plaza=current, rama=branch):
                            recovered = actividad.feed("ficticio", len(rows), branch)
                            for cut in range(1, len(rows) + 1):
                                self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                            self.assertNotIn("externo", repr(recovered[:-1]))
                            for private in ("137", "privada", "original privado"):
                                self.assertNotIn(private, repr(recovered))
                            self.assertEqual([e["actor"] for e in recovered[other:other + 3]],
                                             ["otro", None, "revisor"])
                            self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                              for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                             [(other + 6, "revisor", 3), (len(rows), "externo", 0)])

    def test_reconexion_con_tarea_parcial_solo_en_el_deposito_o_la_convocatoria(self):
        from servidor.administracion import actividad

        partial = dict(task_id="propuestas")
        full = dict(partial, task_version="t1")
        lease = dict(reservation_id="privada")
        reveal = ("round.reveal", "sistema", {})
        cases = [
            [("round.initial", "Atlas", dict(partial, proposal="original privado")),
             ("round.initial", "Duna", partial), reveal],
            [reveal, ("market.publish", "sistema", dict(partial, role="round_proposal")),
             ("market.report", "externo", dict(full, tokens=137))],
            [reveal, ("market.publish", "sistema", dict(full, role="round_proposal")),
             ("market.report", "externo", dict(partial, tokens=137))],
        ]
        for prior in cases:
            rows = [
                *prior,
                ("market.reserve", "externo", dict(partial, founder=False, **lease)),
                ("market.report", "externo", dict(lease, tokens=137)),
                ("round.start", "sistema", {}),
                ("round.initial", "externo", {}),
                ("round.initial", "Duna", {}),
                reveal,
                ("market.report", "externo", dict(lease, tokens=0, complete=True)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history), self.subTest(antecedente=prior):
                for branch in (None, "P1"):
                    recovered = actividad.feed("ficticio", len(rows), branch)
                    for cut in range(1, len(rows) + 1):
                        self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                    for private in ("externo", "137", "privada", "original privado"):
                        self.assertNotIn(private, repr(recovered[:-1]))
                    self.assertEqual([(e["orden"], e["actor"], a["valor"]) for e in recovered
                                      for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                     [(len(rows), "externo", 0)])

    def test_reconexion_reutiliza_tarea_sin_papel_de_ronda_abandonada(self):
        from servidor.administracion import actividad

        task = dict(task_id="propuestas", task_version="t1")
        old = dict(reservation_id="privada-anterior")
        new = dict(reservation_id="privada-actual")
        review = dict(reservation_id="privada-revision")
        start = ("round.start", "sistema", {})
        reveal = ("round.reveal", "sistema", {})
        for restart in ([("tree.revision", "sistema", {})], [start, reveal]):
            for current in (task, dict(task_id="propuestas")):
                rows = [
                    start,
                    ("market.reserve", "Atlas", dict(task, founder=True, agent_id="Atlas", **old)),
                    ("round.initial", "Atlas", {}),
                    *restart,
                    # Se conserva la versión ajena y la revisión pública de la misma tarea.
                    ("market.reserve", "otro", dict(task, task_version="t2", founder=False,
                                                      reservation_id="privada-otra")),
                    ("market.reserve", "externo", dict(current, founder=False, **new)),
                    ("market.report", "externo", dict(new, tokens=137)),
                    ("market.reserve", "revisor", dict(task, founder=False, role="review", **review)),
                    ("market.report", "revisor", dict(review, tokens=3)),
                    start,
                    ("round.initial", "externo", {}),
                    ("round.initial", "Duna", {}),
                    ("market.report", "externo", dict(new, tokens=137)),
                    reveal,
                    ("market.report", "Atlas", dict(old, tokens=137)),
                    ("market.report", "externo", dict(new, tokens=0, complete=True)),
                ]
                history = Historial(SimpleNamespace(
                    sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                    event_id="e", event__question_id="P1", data=data)
                    for n, (kind, actor, data) in enumerate(rows, 1))
                with patch.object(actividad, "timeline", return_value=history):
                    for branch in (None, "P1"):
                        with self.subTest(reinicio=restart, tarea=current, rama=branch):
                            recovered = actividad.feed("ficticio", len(rows), branch)
                            for cut in range(1, len(rows) + 1):
                                self.assertEqual(actividad.feed("ficticio", cut, branch), recovered[:cut])
                            self.assertEqual(recovered[3 + len(restart)]["actor"], "otro")
                            self.assertNotIn("externo", repr(recovered[:-1]))
                            for private in ("Atlas", "privada", "137"):
                                self.assertNotIn(private, repr(recovered))
                            self.assertEqual([(e["actor"], a["valor"]) for e in recovered
                                              for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                                             [("revisor", 3), ("externo", 0)])

    def test_reconexion_separa_medicion_de_plaza_e_informe_de_tarea(self):
        from servidor.administracion import actividad

        task = dict(task_id="revision", task_version="t1")
        lease = dict(reservation_id="privada")
        measured = ("market.report", "Nara", dict(lease, tokens=0, complete=True))
        general = ("market.report", "otro", dict(task, tokens=3))
        for first, second in ((measured, general), (general, measured)):
            rows = [
                ("market.reserve", "Nara", dict(task, founder=True, role="review", **lease)),
                first, second,
                ("market.report", "otro", dict(task, tokens=5, complete=True)),
                ("market.report", "Nara", dict(task, tokens=0, complete=True, **lease)),
            ]
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            with self.subTest(primero=first[1]), patch.object(actividad, "timeline", return_value=history):
                recovered = actividad.feed("ficticio", len(rows), "P1")
                self.assertNotIn("privada", repr(recovered))
                readings = {}
                for cut, event in enumerate(recovered, 1):
                    self.assertEqual(actividad.feed("ficticio", cut, "P1"), recovered[:cut])
                    for entry in event["apuntes"]:
                        if entry["clase"] == "medida":
                            readings[entry["clave"]] = entry["valor"]
                    if cut >= 3:
                        self.assertCountEqual(readings.values(), [0, 3 if cut == 3 else 5])

    def test_apertura_no_autoriza_convocatoria_aplazada_y_conserva_la_critica(self):
        from servidor.administracion import actividad

        task = dict(task_id="siguiente", task_version="t1")

        def last_actor(*rows):
            history = Historial(SimpleNamespace(
                sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                event_id="e", event__question_id="P1", data=data)
                for n, (kind, actor, data) in enumerate(rows, 1))
            with patch.object(actividad, "timeline", return_value=history):
                return actividad.feed("p", len(rows))[-1]["actor"]

        reveal = ("round.reveal", "sistema", {})
        # Publicada antes de la apertura, pero visible después: es otra ronda.
        self.assertIsNone(last_actor(
            ("market.publish", "sistema", dict(task, role="round_proposal", visible_from=3)), reveal,
            ("market.reserve", "externo", dict(task, founder=False, reservation_id="r"))))
        for phase, actor in (("criticar", "Atlas"), ("decidir", "Atlas"), ("proponer", None), (None, None)):
            with self.subTest(phase=phase):
                self.assertEqual(last_actor(reveal, ("market.reserve", "Atlas", dict(
                    founder=True, reservation_id="r", phase=phase))), actor)

    def test_reconexion_sin_tareas_en_convocatoria_ni_plazas(self):
        from servidor.administracion import actividad

        one, two = (dict(reservation_id=f"privada-{n}") for n in (1, 2))
        rows = [
            ("market.publish", "sistema", dict(role="round_proposal")),
            ("market.reserve", "externo", dict(one, founder=False)),
            ("market.report", "externo", dict(one, tokens=137)),
            ("market.reserve", "revisor", dict(two, founder=False, role="review")),
            ("market.report", "revisor", dict(two, tokens=3)),
            ("round.start", "sistema", {}),
            ("round.initial", "externo", {}),
            ("round.initial", "Duna", {}),
            ("round.reveal", "sistema", {}),
            ("market.report", "externo", dict(one, tokens=0, complete=True)),
        ]
        history = Historial(SimpleNamespace(
            sequence=n, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e", event__question_id="P1", data=data)
            for n, (kind, actor, data) in enumerate(rows, 1))
        with patch.object(actividad, "timeline", return_value=history):
            recovered = actividad.feed("ficticio", len(rows), "P1")
            for cut in range(1, len(rows)):
                previous = actividad.feed("ficticio", cut, "P1")
                self.assertEqual(previous, recovered[:cut])
                self.assertNotIn("externo", repr(previous))
        for private in ("privada", "137"):
            self.assertNotIn(private, repr(recovered))
        self.assertEqual([(e["actor"], a["clave"], a["valor"]) for e in recovered
                          for a in e.get("apuntes", ()) if a["clase"] == "medida"],
                         [("revisor", "plaza-4", 3), ("externo", "plaza-2", 0)])

    def test_lectura_de_fase_corresponde_al_inicio_del_intento(self):
        from servidor.administracion import actividad
        from servidor.agentes import consumo
        from servidor.agentes.models import FounderEvent

        project = SimpleNamespace(pk="ficticio")
        turno = dict(project_id=project.pk, event_id="e1", question_id="P1", target_version="V1",
                     execution_id="privado", permission_sequence=1, cut=1, agent_id="Nara",
                     model="ficticio", phase="criticar", request_id="peticion", run_id="intento",
                     estimated_tokens=40, margin=5)
        entry = SimpleNamespace(
            pk=10, sequence=1, kind="start", actor_id="Nara",
            data=dict(project_id=project.pk, agent_id="Nara", turno=turno, run_id="intento",
                      session_id="sesion", reservation_id="reserva", reserved_tokens=45, reserved_micros=1))
        history = Historial(SimpleNamespace(
            sequence=n, project_id=project.pk, kind=kind, actor_id=actor, occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
            event_id="e1", event__question_id="P1", data=data)
            for n, (kind, actor, data) in enumerate([
                ("round.reveal", "sistema", {}), ("usage.founder", "Nara", dict(entry=10))], 1))
        observation = consumo.Observation("unknown", None, False, None, reserved_tokens=45)
        reading = consumo.PhaseReading("e1", "criticar", observation)

        def readings(pk, events, leases, *, phases):
            phases["reserva"] = reading
            return {}

        with (patch.object(actividad, "timeline", return_value=history),
              patch.object(FounderEvent, "owns_identity", {"Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", return_value=Historial([entry])),
              patch.object(consumo, "_runs_at_cut", readings)):
            author, = actividad.founder_activity(project, 2)["authors"]
            self.assertEqual((author["actor"], author["reserved"], author["measured_runs"]), ("Nara", 45, 0))
            for event, phase in (("e2", "criticar"), ("e1", "decidir")):
                reading = consumo.PhaseReading(event, phase, observation)
                with self.subTest(evento=event, fase=phase), self.assertRaises(ValueError):
                    actividad.founder_activity(project, 2)

    def test_reconexion_con_fases_sin_plaza_y_liquidacion_tardia(self):
        from servidor.administracion import actividad
        from servidor.agentes import consumo, fundadores, intentos
        from servidor.agentes.models import FounderAttempt, FounderEvent

        project = SimpleNamespace(pk="ficticio")
        history, ledger = Historial(), Historial()

        def add(kind, actor="sistema", event="e", **data):
            history.append(SimpleNamespace(
                sequence=len(history) + 1, project_id=project.pk, event_id=event,
                event__question_id="P1", occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
                kind=kind, actor_id=actor, data=data, reason="privado"))

        def movement(actor, phase, number, *, reserved=None, measured=None):
            run = f"privado-run-{number}"
            turno = dict(project_id=project.pk, question_id="P1", event_id="e", target_version="V1",
                         execution_id="privado-exec", permission_sequence=1, cut=number,
                         agent_id=actor, model="ficticio", phase=phase, request_id=f"privado-{number}",
                         run_id=run, estimated_tokens=50, margin=5)
            if phase == "proponer":
                turno.update(task_id="privado-tarea", task_version="t1")
            data = dict(turno=turno, project_id=project.pk, agent_id=actor, session_id="privado-sesion",
                        run_id=run, reservation_id=f"privado-reserva-{number}")
            if measured is None:
                kind = "start"
                data.update(reserved_tokens=reserved, reserved_micros=1)
            else:
                kind = "settle"
                data.update(tokens=measured, micros=0, source="adapter")
            pk = 100 + len(ledger)
            ledger.append(SimpleNamespace(pk=pk, sequence=pk, actor_id=actor, kind=kind, data=data))
            add("usage.founder", actor, entry=pk)

        add("round.start")
        movement("Atlas", "proponer", 1, reserved=90)
        add("round.initial", "Atlas", proposal="privado")
        movement("Nara", "proponer", 2, reserved=70)
        movement("Nara", "proponer", 2, measured=17)
        add("round.initial", "Nara", proposal="privado")
        add("round.reveal", event="otra-version")
        add("round.reveal")
        movement("Nara", "criticar", 3, reserved=65)
        movement("Nara", "criticar", 3, measured=0)
        movement("Atlas", "decidir", 4, reserved=60)
        add("round.start")
        movement("Atlas", "proponer", 5, reserved=75)
        movement("Atlas", "proponer", 1, measured=0)
        add("round.start")
        add("round.reveal")

        def timeline(pk, *, until=None):
            self.assertEqual(pk, project.pk)
            return history.filter(sequence__lte=until)

        def movements(pk, selection, *, include_profiles):
            self.assertEqual(pk, project.pk)
            self.assertTrue(include_profiles)
            keys = dict(selection.children)["pk__in"]
            return [entry for entry in ledger if entry.pk in keys]

        def select(*, pk__in, kind__in, data__project_id):
            self.assertEqual(data__project_id, project.pk)
            return Historial(entry for entry in ledger if entry.pk in pk__in and entry.kind in kind__in)

        def totals(panel):
            return [(a["actor"], a["runs"], a["measured_runs"], a["measured"],
                     a["pending_runs"], a["reserved"]) for a in panel["authors"]]

        with (patch.object(actividad, "timeline", timeline),
              patch.object(FounderEvent, "owns_identity", {"Atlas", "Nara"}.__contains__),
              patch.object(FounderEvent.objects, "filter", select),
              patch.object(consumo, "_founder_movements", movements),
              patch.object(FounderAttempt.objects, "filter") as attempts,
              patch.object(fundadores, "_check_phase_ack", lambda pk, kind, data, receipt: data["turno"]),
              patch.object(intentos, "_corresponde", return_value=True),
              patch.object(intentos, "_comprobar_conciliacion") as check):
            # El lector reconstruye el intento por reserva al corte de inicio.
            attempts.return_value.defer.return_value.in_bulk.return_value = {
                entry.data["reservation_id"]: SimpleNamespace(reconciled_at=None)
                for entry in ledger if entry.kind == "start"}
            before = actividad.founder_activity(project, 7)
            self.assertEqual(totals(before), [(None, 2, 1, 17, 1, 90)])
            for secret in ("Atlas", "Nara", "privado"):
                self.assertNotIn(secret, repr(before))
            opened = actividad.founder_activity(project, 8)
            self.assertEqual(totals(opened), [("Atlas", 1, 0, 0, 1, 90), ("Nara", 1, 1, 17, 0, 0)])
            self.assertEqual(totals(actividad.founder_activity(project, 11)),
                             [("Atlas", 2, 0, 0, 2, 150), ("Nara", 2, 2, 17, 0, 0)])
            recovered = actividad.founder_activity(project, len(history))
            self.assertEqual(totals(recovered), [
                ("Atlas", 2, 1, 0, 1, 60), ("Nara", 2, 2, 17, 0, 0), (None, 1, 0, 0, 1, 75)])
            self.assertEqual(opened["milestones"], recovered["milestones"])
            self.assertNotIn("privado", repr(recovered))
            self.assertEqual(before, actividad.founder_activity(project, 7))
            # La misma vista puede incluir una llamada del ensayo con plaza.
            add("market.reserve", "Nara", founder=True, role="review", agent_id="Nara",
                session_id="privado-sesion", reservation_id="privado-ensayo")
            ledger.append(SimpleNamespace(
                pk=200, sequence=200, actor_id="Nara", kind="start",
                data=dict(project_id=project.pk, agent_id="Nara", session_id="privado-sesion",
                          reservation_id="privado-ensayo", run_id="privado-piloto",
                          reserved_tokens=33, reserved_micros=1)))
            add("usage.founder", "Nara", entry=200)
            mixed = actividad.founder_activity(project, len(history))
            self.assertEqual(totals(mixed)[1], ("Nara", 3, 2, 17, 1, 33))
            self.assertNotIn("privado", repr(mixed))
            history[-1].actor_id = "Atlas"
            with self.assertRaises(ValueError):
                actividad.founder_activity(project, len(history))
            check.side_effect = ValueError("Conciliación inválida")
            with self.assertRaises(ValueError):
                actividad.founder_activity(project, 8)


class PruebasFundadores(unittest.TestCase):
    """Descubribles sin configurar Django al importar. Lanzan un hijo privado."""

    def test_reasignacion_exige_version_fiable_y_conserva_la_plaza_de_hoja(self):
        self._hijo("test_reasignacion_exige_version_fiable_y_conserva_la_plaza_de_hoja")

    def test_reconexion_baja_cruzada_y_reasignacion_en_otro_evento(self):
        self._hijo("test_reconexion_baja_cruzada_y_reasignacion_en_otro_evento")

    def test_reconexion_revision_historica_sin_version_no_abre_el_original(self):
        self._hijo("test_reconexion_revision_historica_sin_version_no_abre_el_original")

    def test_reconexion_con_baja_de_otro_evento_de_la_misma_pregunta(self):
        self._hijo("test_reconexion_con_baja_de_otro_evento_de_la_misma_pregunta")

    def test_vencimiento_respeta_intervalo_y_reanuda_desde_el_corte_confirmado(self):
        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
const turno = () => new Promise(resolve => setImmediate(resolve));
const alarmas = new Map(), lecturas = [], vistas = [];
const reloj = {
    setTimeout(fn, ms) { alarmas.set(fn, ms); return fn; },
    clearTimeout(fn) { alarmas.delete(fn); }
};
function disparar(ms) {
    assert.deepEqual([...alarmas.values()], [ms]);
    const [fn] = alarmas.keys();
    alarmas.delete(fn);
    fn();
}
const alta = {proyecto: "p", orden: 1, ultimaActividad: "Alta", apuntes: [
    {clase: "reserva", clave: "plaza-1", valor: 1, unidad: "plaza"}
]};
const baja = {proyecto: "p", orden: 3, ultimaActividad: "Baja", apuntes: [
    {clase: "reserva", clave: "plaza-1", retirar: true}
]};
const sondeo = api.crearSondeo({
    reloj, plazo: 20, intervalo: 5,
    transporte: ({desde, signal}) => new Promise(resolve => lecturas.push({desde, signal, resolve})),
    publicar: vista => vistas.push(vista)
});
(async () => {
    sondeo.seleccionar("p", null, api.instantanea("p", 1, [alta]));
    disparar(20);
    sondeo.actualizar();
    await turno();
    assert.equal(lecturas.length, 1);
    assert.equal(lecturas[0].signal.aborted, true);
    assert.equal(vistas.at(-1).estado, "desconectado");
    disparar(5);
    assert.deepEqual(lecturas.map(l => l.desde), [1, 1]);
    lecturas[1].resolve(api.continuacion("p", 1, 2, []));
    await turno();
    lecturas[0].resolve(api.continuacion("p", 1, 3, [baja]));
    await turno();
    assert.equal(vistas.at(-1).resumen.corte, 2);
    assert.equal(vistas.at(-1).resumen.reservas.length, 1);
    disparar(5);
    assert.equal(lecturas[2].desde, 2);
    lecturas[2].resolve(api.continuacion("p", 2, 3, [baja]));
    await turno();
    assert.deepEqual(vistas.map(v => v.resumen.corte), [1, 1, 2, 3]);
    assert.deepEqual(vistas.at(-1).resumen.reservas, []);
    sondeo.detener();
    assert.equal(alarmas.size, 0);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True,
                              env=dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1"), text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def _hijo(self, nombre):
        env = dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1")
        env.pop("DJANGO_SETTINGS_MODULE", None)
        env[_CHILD] = nombre
        # El hijo busca los módulos en las mismas rutas que este proceso.
        env["PYTHONPATH"] = os.pathsep.join([str(_ROOT), *filter(None, sys.path)])
        proc = subprocess.run([sys.executable, "-B", "-m", "pruebas.test_actividad_fundadores"],
                              cwd=_ROOT, env=env, capture_output=True, text=True, timeout=45)
        detail = proc.stdout + proc.stderr
        # Una línea por causa: el supervisor puede mostrar solo el número.
        self.assertIn(proc.returncode, (0, _SETUP_FAILED, _CASE_FAILED), "El hijo no llegó a ejecutarse\n" + detail)
        self.assertNotEqual(proc.returncode, _SETUP_FAILED, "Django o el panel no cargan en el hijo\n" + detail)
        self.assertEqual(proc.returncode, 0, detail)

    def test_lectura_de_fase_corresponde_al_inicio_del_intento(self):
        self._hijo("test_lectura_de_fase_corresponde_al_inicio_del_intento")

    def test_reconexion_con_fases_sin_plaza_y_liquidacion_tardia(self):
        self._hijo("test_reconexion_con_fases_sin_plaza_y_liquidacion_tardia")

    def test_reconexion_sin_tareas_en_convocatoria_ni_plazas(self):
        self._hijo("test_reconexion_sin_tareas_en_convocatoria_ni_plazas")

    def test_plaza_previa_al_inicio_y_reconexion_tras_apertura(self):
        self._hijo("test_plaza_previa_al_inicio_y_reconexion_tras_apertura")

    def test_requisito_resuelto_desde_otra_rama_sin_hoja_operativa(self):
        self._hijo("test_requisito_resuelto_desde_otra_rama_sin_hoja_operativa")

    def test_reconexion_rechaza_lista_truncada_o_en_otra_lengua(self):
        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
function panel(corte, idioma, hitos, filas) {
    return {
        dataset: {proyecto: "p", corte, idioma, hitos},
        querySelectorAll: () => filas.map(hito => ({dataset: {hito}, textContent: "P1 · Atlas"}))
    };
}
const anterior = panel("3", "es", "1", ["2"]);
const validar = nuevo => api.comprobarHitos(anterior, nuevo, "p", 6);
assert.throws(() => validar(panel("6", "es", "2", ["2"])), api.CorteInvalido);
assert.throws(() => validar(panel("6", "en", "2", ["2", "5"])), api.CorteInvalido);
assert.throws(() => validar(null), api.CorteInvalido);
validar(panel("6", "es", "2", ["2", "5"]));
assert.equal(anterior.dataset.corte, "3");
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True,
                              env=dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1"), text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_reconexion_desde_reserva_sin_rol_antes_del_primer_original(self):
        self._hijo("test_reconexion_desde_reserva_sin_rol_antes_del_primer_original")

    def test_reinicio_no_abre_reservas_abandonadas_ni_admite_claves_repetidas(self):
        self._hijo("test_reinicio_no_abre_reservas_abandonadas_ni_admite_claves_repetidas")

    def test_reconexion_no_atribuye_informes_de_rondas_abandonadas(self):
        self._hijo("test_reconexion_no_atribuye_informes_de_rondas_abandonadas")

    def test_consumo_de_originales_se_atribuye_al_abrir_su_ronda(self):
        self._hijo("test_consumo_de_originales_se_atribuye_al_abrir_su_ronda")

    def test_acuses_de_plaza_diferida_y_cambio_de_version(self):
        self._hijo("test_acuses_de_plaza_diferida_y_cambio_de_version")

    def test_consumo_por_autor(self):
        self._hijo("test_consumo_por_autor_distingue_reservado_desconocido_y_cero")

    def test_hitos_bloqueo_y_ramas(self):
        self._hijo("test_hitos_bloqueo_y_ramas_por_corte")

    def test_privacidad_antes_de_la_apertura(self):
        self._hijo("test_privacidad_antes_de_la_apertura")

    def test_reconexion(self):
        self._hijo("test_reconexion_conserva_el_prefijo_por_corte")

    def test_bloqueos_vigentes_en_dos_lenguas(self):
        self._hijo("test_bloqueos_vigentes_en_dos_lenguas")

    def test_panel_al_reconectar_con_liquidacion_tardia(self):
        self._hijo("test_panel_al_reconectar_con_liquidacion_tardia")

    def test_apertura_y_bloqueo_de_la_version_vigente(self):
        self._hijo("test_apertura_y_bloqueo_de_la_version_vigente")

    def test_panel_denegado_antes_de_leer_el_proyecto(self):
        self._hijo("test_panel_denegado_antes_de_leer_el_proyecto")

    def test_varias_fases_de_una_reserva_y_contadores_invalidos(self):
        self._hijo("test_varias_fases_de_una_reserva_y_contadores_invalidos")

    def test_apertura_por_atlas_con_original_unico_de_nara(self):
        self._hijo("test_apertura_por_atlas_con_original_unico_de_nara")

    def test_reserva_diferida_no_revela_autor_ni_consumo(self):
        self._hijo("test_reserva_diferida_no_revela_autor_ni_consumo")

    def test_publicacion_sin_rol_sella_la_reserva_fundadora_hasta_la_apertura(self):
        self._hijo("test_publicacion_sin_rol_sella_la_reserva_fundadora_hasta_la_apertura")

    def test_reconexion_con_convocatoria_diferida_sin_rol_espera_la_apertura(self):
        self._hijo("test_reconexion_con_convocatoria_diferida_sin_rol_espera_la_apertura")

    def test_reconexion_oculta_informe_sin_plaza_de_reserva_anticipada(self):
        self._hijo("test_reconexion_oculta_informe_sin_plaza_de_reserva_anticipada")

    def test_reconexion_sin_version_fiable_no_atribuye_informes_ni_hereda_papel(self):
        self._hijo("test_reconexion_sin_version_fiable_no_atribuye_informes_ni_hereda_papel")

    def test_reconexion_con_informes_generales_sin_evento_ni_plaza(self):
        self._hijo("test_reconexion_con_informes_generales_sin_evento_ni_plaza")

    def test_reconexion_sin_tarea_antes_de_la_primera_plaza_de_propuestas(self):
        self._hijo("test_reconexion_sin_tarea_antes_de_la_primera_plaza_de_propuestas")

    def test_reconexion_con_informe_general_cuando_solo_el_deposito_identifica_la_tarea(self):
        self._hijo("test_reconexion_con_informe_general_cuando_solo_el_deposito_identifica_la_tarea")

    def test_reconexion_sin_evento_no_anticipa_una_convocatoria_aplazada(self):
        self._hijo("test_reconexion_sin_evento_no_anticipa_una_convocatoria_aplazada")

    def test_reconexion_al_republicar_una_version_aun_aplazada(self):
        self._hijo("test_reconexion_al_republicar_una_version_aun_aplazada")

    def test_plaza_fundadora_sin_evento_respeta_el_aplazamiento_de_otra_rama(self):
        self._hijo("test_plaza_fundadora_sin_evento_respeta_el_aplazamiento_de_otra_rama")

    def test_reconexion_sella_plaza_externa_compatible_con_propuestas_de_otro_ambito(self):
        self._hijo("test_reconexion_sella_plaza_externa_compatible_con_propuestas_de_otro_ambito")

    def test_reconexion_papel_publico_no_abre_convocatoria_con_version_incompleta(self):
        self._hijo("test_reconexion_papel_publico_no_abre_convocatoria_con_version_incompleta")

    def test_reconexion_revision_fundadora_con_version_parcial_en_el_mismo_ambito(self):
        self._hijo("test_reconexion_revision_fundadora_con_version_parcial_en_el_mismo_ambito")

    def test_reconexion_republicacion_parcial_aplazada_mas_alla_de_la_apertura(self):
        self._hijo("test_reconexion_republicacion_parcial_aplazada_mas_alla_de_la_apertura")

    def test_reconexion_con_convocatoria_sin_identificador_y_plaza_con_version(self):
        self._hijo("test_reconexion_con_convocatoria_sin_identificador_y_plaza_con_version")

    def test_reconexion_sin_evento_durante_ronda_sin_tarea_identificada(self):
        self._hijo("test_reconexion_sin_evento_durante_ronda_sin_tarea_identificada")

    def test_reconexion_fase_posterior_no_abre_convocatoria_general(self):
        self._hijo("test_reconexion_fase_posterior_no_abre_convocatoria_general")

    def test_reconexion_fase_con_convocatoria_republicada_o_sin_identificar(self):
        self._hijo("test_reconexion_fase_con_convocatoria_republicada_o_sin_identificar")

    def test_reconexion_republicar_como_revision_no_abre_las_propuestas(self):
        self._hijo("test_reconexion_republicar_como_revision_no_abre_las_propuestas")

    def test_reconexion_papel_publico_no_abre_un_deposito_pendiente(self):
        self._hijo("test_reconexion_papel_publico_no_abre_un_deposito_pendiente")

    def test_reconexion_revision_externa_espera_la_propuesta_general_sin_version(self):
        self._hijo("test_reconexion_revision_externa_espera_la_propuesta_general_sin_version")

    def test_reconexion_revision_externa_con_convocatoria_local_sin_version_fiable(self):
        self._hijo("test_reconexion_revision_externa_con_convocatoria_local_sin_version_fiable")

    def test_reconexion_propuesta_declarada_solo_en_la_plaza_con_version_parcial(self):
        self._hijo("test_reconexion_propuesta_declarada_solo_en_la_plaza_con_version_parcial")

    def test_reconexion_otra_plaza_no_acredita_por_si_sola_la_revision_externa(self):
        self._hijo("test_reconexion_otra_plaza_no_acredita_por_si_sola_la_revision_externa")

    def test_reconexion_dos_plazas_sin_version_no_acreditan_una_revision_separada(self):
        self._hijo("test_reconexion_dos_plazas_sin_version_no_acreditan_una_revision_separada")

    def test_reconexion_deposito_pendiente_prevalece_sobre_la_revision_de_cualquier_plaza(self):
        self._hijo("test_reconexion_deposito_pendiente_prevalece_sobre_la_revision_de_cualquier_plaza")

    def test_reconexion_revision_anterior_al_deposito_o_convocatoria(self):
        self._hijo("test_reconexion_revision_anterior_al_deposito_o_convocatoria")

    def test_reconexion_deposito_e_informe_solo_citan_la_plaza(self):
        self._hijo("test_reconexion_deposito_e_informe_solo_citan_la_plaza")

    def test_reconexion_deposito_recupera_la_version_de_la_plaza_pendiente(self):
        self._hijo("test_reconexion_deposito_recupera_la_version_de_la_plaza_pendiente")

    def test_reconexion_deposito_parcial_recupera_solo_la_version_omitida(self):
        self._hijo("test_reconexion_deposito_parcial_recupera_solo_la_version_omitida")

    def test_reconexion_deposito_parcial_exige_titular_de_la_plaza(self):
        self._hijo("test_reconexion_deposito_parcial_exige_titular_de_la_plaza")

    def test_reconexion_deposito_parcial_cita_una_plaza_general_o_de_otra_ronda(self):
        self._hijo("test_reconexion_deposito_parcial_cita_una_plaza_general_o_de_otra_ronda")

    def test_reconexion_deposito_contradictorio_no_toma_la_version_de_la_plaza(self):
        self._hijo("test_reconexion_deposito_contradictorio_no_toma_la_version_de_la_plaza")

    def test_reconexion_deposito_discrepa_de_la_tarea_o_version_reservada(self):
        self._hijo("test_reconexion_deposito_discrepa_de_la_tarea_o_version_reservada")

    def test_reconexion_revision_vinculada_a_su_propia_apertura(self):
        self._hijo("test_reconexion_revision_vinculada_a_su_propia_apertura")

    def test_reconexion_convocatoria_posterior_vincula_la_plaza_a_su_ronda(self):
        self._hijo("test_reconexion_convocatoria_posterior_vincula_la_plaza_a_su_ronda")

    def test_reconexion_sin_evento_distingue_versiones_en_ronda_pendiente(self):
        self._hijo("test_reconexion_sin_evento_distingue_versiones_en_ronda_pendiente")

    def test_plaza_fundadora_general_no_anticipa_la_propuesta_de_una_rama(self):
        self._hijo("test_plaza_fundadora_general_no_anticipa_la_propuesta_de_una_rama")

    def test_reconexion_no_hereda_visibilidad_ni_papel_de_otra_version(self):
        self._hijo("test_reconexion_no_hereda_visibilidad_ni_papel_de_otra_version")

    def test_evidencia_explicita_de_la_convocatoria_permite_atribuir_en_publico(self):
        self._hijo("test_evidencia_explicita_de_la_convocatoria_permite_atribuir_en_publico")

    def test_reconexion_con_papel_desconocido_espera_la_apertura(self):
        self._hijo("test_reconexion_con_papel_desconocido_espera_la_apertura")

    def test_reconexion_atribuye_revision_publica_durante_una_ronda_pendiente(self):
        self._hijo("test_reconexion_atribuye_revision_publica_durante_una_ronda_pendiente")

    def test_reconexion_entre_rondas_sella_la_nueva_convocatoria(self):
        self._hijo("test_reconexion_entre_rondas_sella_la_nueva_convocatoria")

    def test_reconexion_sella_plaza_externa_que_reutiliza_tarea_entre_rondas(self):
        self._hijo("test_reconexion_sella_plaza_externa_que_reutiliza_tarea_entre_rondas")

    def test_reconexion_reutiliza_tarea_abierta_sin_papel_historico(self):
        self._hijo("test_reconexion_reutiliza_tarea_abierta_sin_papel_historico")

    def test_reconexion_entre_rondas_oculta_informe_de_propuesta_sin_plaza(self):
        self._hijo("test_reconexion_entre_rondas_oculta_informe_de_propuesta_sin_plaza")

    def test_reconexion_valida_la_plaza_y_el_autor_del_informe(self):
        self._hijo("test_reconexion_valida_la_plaza_y_el_autor_del_informe")

    def test_reconexion_informe_ajeno_de_plaza_externa_sin_papel(self):
        self._hijo("test_reconexion_informe_ajeno_de_plaza_externa_sin_papel")

    def test_reconexion_apertura_no_acredita_informes_ajenos_sin_papel(self):
        self._hijo("test_reconexion_apertura_no_acredita_informes_ajenos_sin_papel")

    def test_reconexion_informe_minimo_ajeno_tras_medicion_del_titular(self):
        self._hijo("test_reconexion_informe_minimo_ajeno_tras_medicion_del_titular")

    def test_reconexion_no_reasigna_una_reserva_externa_duplicada(self):
        self._hijo("test_reconexion_no_reasigna_una_reserva_externa_duplicada")

    def test_reconexion_con_informe_tardio_de_plaza_ya_abierta(self):
        self._hijo("test_reconexion_con_informe_tardio_de_plaza_ya_abierta")

    def test_reconexion_atribuye_propuesta_tardia_durante_la_ronda_siguiente(self):
        self._hijo("test_reconexion_atribuye_propuesta_tardia_durante_la_ronda_siguiente")

    def test_reconexion_entre_rondas_exige_titular_y_respeta_tarea_omitida(self):
        self._hijo("test_reconexion_entre_rondas_exige_titular_y_respeta_tarea_omitida")

    def test_reconexion_renovacion_sin_papel_exige_titular(self):
        self._hijo("test_reconexion_renovacion_sin_papel_exige_titular")

    def test_reconexion_solo_retira_la_plaza_de_la_rama_correcta(self):
        self._hijo("test_reconexion_solo_retira_la_plaza_de_la_rama_correcta")

    def test_reconexion_bajas_cruzadas_sin_evento_y_con_sesion_o_plaza_ajena(self):
        self._hijo("test_reconexion_bajas_cruzadas_sin_evento_y_con_sesion_o_plaza_ajena")

    def test_reconexion_baja_privada_valida_retira_solo_su_plaza(self):
        self._hijo("test_reconexion_baja_privada_valida_retira_solo_su_plaza")

    def test_reconexion_conserva_mediciones_que_omiten_la_tarea(self):
        self._hijo("test_reconexion_conserva_mediciones_que_omiten_la_tarea")

    def test_reconexion_sin_tarea_no_anticipa_una_convocatoria_aplazada(self):
        self._hijo("test_reconexion_sin_tarea_no_anticipa_una_convocatoria_aplazada")

    def test_reconexion_con_tarea_contradictoria_no_anticipa_una_convocatoria_aplazada(self):
        self._hijo("test_reconexion_con_tarea_contradictoria_no_anticipa_una_convocatoria_aplazada")

    def test_reconexion_aplica_ambos_aplazamientos_con_versiones_parciales(self):
        self._hijo("test_reconexion_aplica_ambos_aplazamientos_con_versiones_parciales")

    def test_reconexion_con_tarea_parcial_solo_en_el_deposito_o_la_convocatoria(self):
        self._hijo("test_reconexion_con_tarea_parcial_solo_en_el_deposito_o_la_convocatoria")

    def test_reconexion_sella_plaza_externa_incompleta_entre_rondas(self):
        self._hijo("test_reconexion_sella_plaza_externa_incompleta_entre_rondas")

    def test_reconexion_sella_plaza_externa_sin_tarea_hasta_su_apertura(self):
        self._hijo("test_reconexion_sella_plaza_externa_sin_tarea_hasta_su_apertura")

    def test_reconexion_conserva_antecedentes_sin_version_entre_rondas(self):
        self._hijo("test_reconexion_conserva_antecedentes_sin_version_entre_rondas")

    def test_reconexion_reutiliza_tarea_sin_papel_de_ronda_abandonada(self):
        self._hijo("test_reconexion_reutiliza_tarea_sin_papel_de_ronda_abandonada")

    def test_reconexion_separa_medicion_de_plaza_e_informe_de_tarea(self):
        self._hijo("test_reconexion_separa_medicion_de_plaza_e_informe_de_tarea")

    def test_apertura_no_autoriza_convocatoria_aplazada_y_conserva_la_critica(self):
        self._hijo("test_apertura_no_autoriza_convocatoria_aplazada_y_conserva_la_critica")

    def test_reconexion_rechaza_panel_truncado_antes_del_primer_hito(self):
        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
function panel(corte, fin) {
    return {
        dataset: {proyecto: "p", corte, idioma: "es", hitos: "0"},
        lastElementChild: {dataset: fin ? {finFundadores: fin} : {}},
        querySelectorAll: () => []
    };
}
const previo = panel("2", "2");
const validar = nuevo => api.comprobarHitos(previo, nuevo, "p", 3);
assert.throws(() => validar(panel("3")), api.CorteInvalido);
assert.throws(() => validar(panel("3", "2")), api.CorteInvalido);
validar(panel("3", "3"));
assert.equal(previo.dataset.corte, "2");
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True,
                              env=dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1"), text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_reconexion_valida_hitos_de_otras_ramas(self):
        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
const panel = (corte, ...filas) => ({
    dataset: {proyecto: "p", corte: String(corte)},
    querySelectorAll: selector => {
        assert.equal(selector, "[data-hito]");
        return filas.map(([n, texto]) => ({dataset: {hito: String(n)}, textContent: texto}));
    }
});
const apertura = [2, "P1 · Atlas · Nara"];
const critica = [4, "P2 · Nara"];
const decision = [7, "P1 · Atlas"];
const previo = panel(5, apertura, critica);
const recuperar = (...filas) => api.comprobarHitos(previo, panel(7, ...filas), "p", 7);
for (const filas of [[apertura, decision], [apertura, [4, "P2 · Atlas"], decision],
                     [critica, apertura, decision], [apertura, critica, [5, "P3 · Atlas"]],
                     [apertura, critica, decision, decision], [apertura, critica, [8, "P3 · Nara"]]]) {
    assert.throws(() => recuperar(...filas), api.CorteInvalido);
}
assert.throws(() => api.comprobarHitos(previo, previo, "otro", 5), api.CorteInvalido);
assert.throws(() => api.comprobarHitos(previo, previo, "p", 7), api.CorteInvalido);
recuperar(apertura, critica, decision);
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True,
                              env=dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1"), text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_reconexion_no_reescribe_hitos_anteriores_al_ultimo(self):
        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
const original = {proyecto: "p", pregunta: "P1", orden: 1, actor: null,
                  ultimaActividad: "Propuesta registrada"};
const apertura = {...original, orden: 3, actor: "Sistema", ultimaActividad: "Debate abierto"};
const critica = {...original, orden: 5, actor: "Nara", ultimaActividad: "Comentario registrado"};
const inicial = api.instantanea("p", 2, [original], "P1").resolver("p", null, null);
const previo = api.continuacion("p", 2, 3, [apertura], "P1").resolver("p", 2, inicial);
const recuperar = eventos => api.instantanea("p", 5, eventos, "P1").resolver("p", null, previo);
assert.throws(() => recuperar([{...original, actor: "Atlas"}, apertura, critica]), api.CorteInvalido);
assert.throws(() => recuperar([apertura, critica]), api.CorteInvalido);
const final = recuperar([critica, original, apertura]);
assert.equal(final.corte, 5);
assert.equal(final.actor, "Nara");
assert.equal(previo.corte, 3);
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True,
                              env=dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1"), text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_sondeo_descarta_respuesta_tardia_y_recupera_el_corte(self):
        script = r"""
const assert = require("node:assert/strict");
const api = require("./servidor/administracion/templates/portal/actividad.js");
const turno = () => new Promise(resolve => setImmediate(resolve));
const base = {proyecto: "p", orden: 1, pregunta: "P1", bloqueo: "P2",
              ultimaActividad: "Requisito"};
const fin = {...base, orden: 2, bloqueo: null, ultimaActividad: "Decisión"};
const foto = (...eventos) => api.instantanea("p", eventos.length, eventos, "P1");
const lecturas = [], vistas = [];
const sondeo = api.crearSondeo({
    reloj: {setTimeout: () => 1, clearTimeout: () => {}},
    transporte: ({desde, signal}) => new Promise(resolver => {
        lecturas.push({desde, signal, resolver});
    }),
    publicar: datos => vistas.push(datos)
});
(async () => {
    sondeo.seleccionar("p", null, foto(base));
    sondeo.desconectar();
    assert.equal(vistas.at(-1).estado, "desconectado");
    sondeo.actualizar();
    await turno();
    assert.equal(lecturas[0].signal.aborted, true);
    assert.deepEqual(lecturas.map(l => l.desde), [1, 1]);
    lecturas[0].resolver(foto(base, fin));
    lecturas[1].resolver(foto({...base, bloqueo: "P3"}, fin));
    await turno();
    assert.equal(vistas.at(-1).estado, "recuperando");
    assert.equal(vistas.at(-1).resumen.bloqueo, "P2");
    sondeo.actualizar();
    assert.equal(lecturas[2].desde, null);
    lecturas[2].resolver(foto(base, fin));
    await turno();
    assert.equal(vistas.at(-1).estado, "vivo");
    assert.equal(vistas.at(-1).resumen.bloqueo, null);
    assert.deepEqual(vistas.map(v => v.resumen.corte), [1, 1, 1, 2]);
    sondeo.detener();
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
        proc = subprocess.run(["node", "-e", script], cwd=_ROOT, capture_output=True,
                              env=dict(os.environ, LA_HORDA_SOLO_FICTICIOS="1"), text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__" and os.environ.get(_CHILD):
    try:
        _configurar()
        from servidor.administracion import actividad as _panel  # noqa: F401
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(_SETUP_FAILED)

    class CasoPrivado(CasosDjango, unittest.TestCase):
        pass

    suite = unittest.TestSuite([CasoPrivado(os.environ[_CHILD])])
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    sys.exit(0 if result.wasSuccessful() else _CASE_FAILED)

