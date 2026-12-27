"""Escenario ficticio de T007 en un proceso Django aislado."""

import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import django
from django.conf import settings
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction

from herramientas.postgresql import Cluster


def configure(engine, root, *, additional_apps=(), **options):
    database = {"ENGINE": "django.db.backends." + engine, "NAME": root / "history.db"}
    if engine == "sqlite3":
        # Reservar la escritura al entrar en atomic. Evita escalar una lectura
        # en dos aceptaciones concurrentes que comprueban la pausa del proyecto.
        database["OPTIONS"] = {"transaction_mode": "IMMEDIATE"}
    if engine == "postgresql":
        params = Cluster(root).connection()
        database.update(NAME=params["dbname"], HOST=params["host"], PORT=params["port"],
                        USER=params["user"], OPTIONS={"passfile": "/dev/null/none"})
    settings.configure(INSTALLED_APPS=["servidor.investigacion", "servidor.telemetria",
                                       *additional_apps],
                       DATABASES={"default": database}, USE_TZ=True, TIME_ZONE="UTC", **options)
    django.setup()


def exercise():
    from servidor.investigacion.history import history, movement_records, record_version
    from servidor.investigacion.models import ResearchEvent
    from servidor.telemetria.models import QuestionEvent

    if connection.introspection.table_names():
        raise RuntimeError("La base de ensayo debe estar vacía")
    call_command("makemigrations", "telemetria", check=True, dry_run=True, verbosity=0)
    call_command("migrate", verbosity=0)
    call_command("migrate", "telemetria", "zero", verbosity=0)
    assert QuestionEvent._meta.db_table not in connection.introspection.table_names()
    call_command("migrate", verbosity=0)
    first = dict(event_id="E1", project_id="01", question_id="P17", version=1,
                 text="¿Qué tarifa tiene la sede?", author_id="Ana", origin="acta-1",
                 rule_id="R", rule_version=1, reason="Alta")
    second = dict(first, event_id="E2", version=2, text="¿Qué tarifa horaria tiene la sede?",
                  author_id="Luis", origin="mensaje-2", rule_version=2,
                  reason="Precisar unidad", run_id="ensayo-2")

    def publish(project, number, event):
        ResearchEvent.objects.create(project_id=project, sequence=number, event_id=event,
                                     kind="round.initial", data={"general_objective": "Reservado",
                                                                 "request_id": "Reintento", "action": "Privada"},
                                     actor_id="Ana", rule_id="R", rule_version=1, reason="Motivo privado")

    original = record_version(**first)
    failure = RuntimeError("Corte tras registrar V2")
    try:
        with transaction.atomic():
            record_version(**second)
            assert history("01", "P17").get(version=2).event_id == "E2"
            publish("01", 1, "E1")
            publish("01", 2, "E2")
            assert [r.event_id for r in movement_records("01", [2, 1], until=2)] == ["E1", "E2"]
            raise failure
    except RuntimeError as error:
        if error is not failure:
            raise
    connection.close()
    surviving = history("01", "P17").get()
    assert surviving.recorded_at == original.recorded_at
    assert all(getattr(surviving, k) == v for k, v in first.items())
    assert not QuestionEvent.objects.filter(event_id=second["event_id"]).exists()
    assert not ResearchEvent.objects.filter(project_id="01").exists()
    dates = [original.recorded_at, record_version(**second).recorded_at]
    connection.close()
    rows = list(history("01", "P17"))
    assert len(rows) == 2
    for row, data, date, action in zip(rows, (first, second), dates, ("create", "edit")):
        assert row.action == action and row.recorded_at == date and date.tzinfo
        assert all(getattr(row, key) == value for key, value in data.items())
        assert record_version(**data).recorded_at == date
        print(row.event_id, row.version, date.isoformat(), row.text, row.author_id,
              row.origin, row.rule_id, row.rule_version)

    def rejected(error, operation):
        try:
            operation()
        except error:
            return
        raise AssertionError("Escritura indebida")

    rejected(ValueError, lambda: record_version(**dict(first, text="Otro texto")))
    rejected(ValueError, lambda: record_version(**dict(first, origin="  ")))
    for changes in (dict(version=2), dict(version=4), dict(project_id="02"),
                    dict(question_id="P18"), dict(version=3, author_id="")):
        data = dict(second, **changes, event_id="E3")
        rejected(IntegrityError, lambda: QuestionEvent.objects.create(**data))
    rejected(IntegrityError, lambda: history("01", "P17").update(text="Cambio"))
    rejected(IntegrityError, lambda: history("01", "P17").delete())
    candidate = dict(first, question_id="P18", event_id="E8")
    for key in ("author_id", "origin", "rule_id", "reason", "text", "run_id", "event_id"):
        values = dict(candidate, **{key: " \t\n\u00a0"})
        rejected(IntegrityError, lambda: QuestionEvent.objects.create(**values))
    rejected(IntegrityError, lambda: QuestionEvent.objects.create(
        **candidate, recorded_at=datetime(1980, 1, 1, tzinfo=timezone.utc)))
    if connection.vendor == "sqlite":
        # REPLACE puede borrar una fila previa sin disparar el guardián de DELETE.
        with connection.cursor() as cursor:
            for event_id, question in (("E7", "P17"), ("E1", "P18")):
                rejected(IntegrityError, lambda: cursor.execute("""
                    INSERT OR REPLACE INTO telemetria_questionevent
                    (event_id,project_id,question_id,version,text,author_id,origin,
                     rule_id,rule_version,reason)
                    VALUES (%s,'01',%s,1,'Otro texto','Ana','acta','R',1,'Cambio')
                """, [event_id, question]))
    call_command("migrate", "telemetria", "0002", verbosity=0)
    call_command("migrate", "telemetria", "0003", verbosity=0)
    assert list(history("01", "P17").values_list("recorded_at", flat=True)) == dates
    record_version(**dict(first, project_id="02", event_id="E4"))
    call_command("migrate", verbosity=0)
    texts = history("01", "P17").values_list("text", flat=True)
    assert list(texts) == [first["text"], second["text"]]
    assert QuestionEvent.objects.count() == 3

    # P17 existe en ambos proyectos. Una versión registrada sin movimiento
    # publicado no puede aparecer en el índice de otro corte.
    for project, number, event in (("01", 1, "E1"), ("01", 2, "E2"), ("02", 1, "E4")):
        publish(project, number, event)
    entries = list(movement_records("01", [1, 2, 99], until=1))
    assert [(r.question, r.event_id) for r in entries] == [("P17", "E1")]
    assert not {"data", "reason", "actor_id", "text"}.intersection(entries[0]._fields)
    assert entries[0].request is None and entries[0].action is None
    steps = [3, 2, 1, 2, 3, 4, 99]
    early = list(movement_records("01", steps, until=2))
    assert [(r.sequence, r.event_id) for r in early] == [(1, "E1"), (2, "E2")]
    for project in ("01", "02"):
        movements = movement_records(project, steps, until=2)
        assert [r.event_id for r in movements] == [r.event_id for r in history(project, "P17")]
    assert not movement_records("01", [], until=2)
    record_version(**dict(first, question_id="P18", event_id="E5"))
    ResearchEvent.objects.create(project_id="01", sequence=3, event_id="E2",
                                 kind="tree.merge", data={"source": "P17", "source_event": "E2",
                                                          "target": "P18", "target_event": "E5"},
                                 actor_id="Ana", rule_id="R", rule_version=1, reason="Fusionar")
    merged = movement_records("01", [3], until=3).get()
    assert (merged.question, merged.event_id, merged.target) == ("P17", "E2", "P18")
    assert not {"data", "reason", "actor_id", "text"}.intersection(merged._fields)
    assert not movement_records("01", [3], until=2)
    full = list(movement_records("01", steps, until=3))
    assert full == [*early, merged]
    # La edición siguiente pertenece al destino de la fusión.
    record_version(**dict(second, question_id="P18", event_id="E6"))
    check_projections()
    connection.close()
    assert list(movement_records("01", steps, until=2)) == early
    assert list(movement_records("01", steps, until=3)) == full
    assert [r.event_id for r in history("01", "P17")] == ["E1", "E2"]
    assert [r.event_id for r in history("01", "P18")] == ["E5", "E6"]
    check_conflicts(first, second)
    check_competing_versions(first)


def projection_cases():
    # Una clave de otra clase de movimiento no debe pasar a la proyección.
    cases = (
        ("tree.decision", {"decision": "split", "request_id": "privado"}, {"decision": "split"}),
        ("round.comment", {"action": "ampliar", "target": 2, "state": "otro"},
         {"action": "ampliar", "target": 2}),
        ("trial.result", {"state": "open", "comparison": {"phase": "review"}},
         {"state": "open", "phase": "review"}),
        ("help.request", {"request_id": "H04", "action": "oculta"}, {"request": "H04"}),
    )
    return cases + tuple((kind, {}, {}) for kind, _, _ in cases)


def check_projections():
    from servidor.investigacion.history import movement_records
    from servidor.investigacion.models import ResearchEvent

    cases = projection_cases()
    steps = range(4, 4 + len(cases))
    for number, (kind, data, _) in zip(steps, cases, strict=True):
        ResearchEvent.objects.create(project_id="01", sequence=number, event_id="E6", kind=kind,
                                     data=data, actor_id="Ana", rule_id="R", rule_version=1, reason="Lectura")
    columns = ("decision", "action", "state", "target", "request", "phase")
    rows = list(movement_records("01", steps, until=steps[-1]))
    for n, row, (kind, _, expected) in zip(steps, rows, cases, strict=True):
        assert (row.sequence, row.question, row.event_id, row.kind) == (n, "P18", "E6", kind)
        assert {k: getattr(row, k) for k in columns} == {k: expected.get(k) for k in columns}
    # Repetir con pasos fuera de orden, duplicados y posteriores al corte.
    requested = [*reversed(steps), 4, 9, 99]
    for cut in (3, 4, 8, 9):
        assert list(movement_records("01", requested, until=cut)) == [
            row for row in rows if row.sequence <= cut]


def postgres_projections():
    """Emitir la consulta de Django para ejecutarla también sin servidor ni socket."""
    from uuid import uuid4
    from psycopg.sql import Literal
    from psycopg.types.json import Jsonb
    from servidor.investigacion.history import movement_records

    expected = []
    for number, (kind, data, fields) in enumerate(projection_cases(), 1):
        row = (uuid4(), "01", number, "E2", kind, "Ana", "R", 1, "Lectura", Jsonb(data))
        print("INSERT INTO investigacion_researchevent "
              "(uid,project_id,sequence,event_id,kind,actor_id,rule_id,rule_version,reason,data) "
              "VALUES (" + ", ".join(Literal(value).as_string() for value in row) + ");")
        expected.append(dict(sequence=number, event_id="E2", question="P17", kind=kind, **fields))

    steps = [*range(len(expected), 0, -1), 1, 3, 99]
    for cut in (5, len(expected)):
        query = movement_records("01", steps, until=cut).query
        sql, params = query.sql_with_params()
        statement = sql % tuple(Literal(value).as_string() for value in params)
        print("SELECT jsonb_agg(jsonb_strip_nulls(to_jsonb(m))) =",
              Literal(Jsonb(expected[:cut])).as_string(), "AS matches FROM (" + statement + ") m;")


def check_conflicts(first, second):
    from servidor.investigacion.history import history, record_version

    projects = (("03", "P31"), ("04", "P32"))
    versions = [dict(template, project_id=project, question_id=question, event_id=f"{question}-v{version}")
                for version, template in enumerate((first, second), 1) for project, question in projects]
    dates = [record_version(**data).recorded_at for data in versions]

    def snapshot():
        return [list(history(*pair).values()) for pair in projects]

    saved = snapshot()
    changes = dict(project_id="04", question_id="P32", author_id="Luis", rule_id="R2",
                   rule_version=2, run_id="ensayo-1")
    for key, value in changes.items():
        try:
            record_version(**dict(versions[0], **{key: value}))
        except ValueError:
            pass
        else:
            raise AssertionError(f"Reintento incompatible aceptado para {key}")
        assert snapshot() == saved
        assert [record_version(**data).recorded_at for data in versions] == dates
        assert snapshot() == saved


def check_competing_versions(first):
    """Las dos conexiones disputan una versión, cada una con su propio evento."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from time import monotonic, sleep
    from servidor.investigacion.history import history, record_version
    from servidor.telemetria.models import QuestionEvent

    barrier = Barrier(2, timeout=5)
    pids = [None, None]
    base = dict(first, project_id="05", question_id="P41")
    for version, event in enumerate(("E18", "E19", "E20"), 1):
        record_version(**dict(base, event_id=event, version=version))
    previous = list(history("05", "P41").values())
    drafts = [dict(base, event_id=event, version=4, author_id=author, run_id=event,
                   text=f"¿Qué tarifa propone {author}?") for event, author in (("E21", "Ana"), ("E22", "Luis"))]

    def postgres_write(index):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '10s'")
            cursor.execute("SELECT pg_backend_pid()")
            pids[index], = cursor.fetchone()
            barrier.wait()
            assert pids[0] != pids[1]
            row = record_version(**drafts[index])
            # Retener V4 hasta observar que esta transacción bloquea a la otra.
            deadline = monotonic() + 5
            while True:
                cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))",
                               [pids[1 - index]])
                if cursor.fetchone()[0]:
                    return row.recorded_at
                if monotonic() >= deadline:
                    raise AssertionError("No hubo contención entre E21 y E22")
                sleep(0.02)

    def attempt(index):
        try:
            if connection.vendor == "postgresql":
                return postgres_write(index)
            # SQLite serializa al entrar en BEGIN IMMEDIATE. Sincronizar antes.
            connection.ensure_connection()
            pids[index] = id(connection.connection)
            barrier.wait()
            assert pids[0] != pids[1]
            with transaction.atomic():
                return record_version(**drafts[index]).recorded_at
        except IntegrityError as exc:
            if connection.vendor == "postgresql":
                assert exc.__cause__.diag.constraint_name == "unique_question_version"
            else:
                assert "Inserción de historial inválida" in str(exc)
            return None
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, range(2), timeout=18))
    winner, = [i for i, date in enumerate(results) if date is not None]
    connection.close()
    stored = history("05", "P41").get(version=4)
    assert (stored.pk, stored.recorded_at) == (drafts[winner]["event_id"], results[winner])
    assert not QuestionEvent.objects.filter(event_id=drafts[1 - winner]["event_id"]).exists()
    accepted = record_version(**drafts[winner])
    assert accepted.recorded_at == results[winner]
    assert all(getattr(accepted, k) == v for k, v in drafts[winner].items())
    record_version(**dict(base, event_id="E23", version=5))
    connection.close()
    assert list(history("05", "P41").filter(version__lt=4).values()) == previous
    assert [(r.version, r.event_id) for r in history("05", "P41")] == [
        (1, "E18"), (2, "E19"), (3, "E20"), (4, accepted.event_id), (5, "E23")]


@contextmanager
def postgres_editor():
    """Emitir el DDL de Django, incluidas las operaciones diferidas, sin conexión de red."""
    from unittest.mock import patch
    from psycopg.sql import Literal

    def compose(sql, params):
        return sql % tuple(Literal(v).as_string() for v in params)

    with patch.object(connection.ops, "compose_sql", compose):
        with connection.schema_editor(collect_sql=True, atomic=False) as editor:
            # La transacción se abre en PostgreSQL al aplicar el SQL.
            with patch.object(editor, "atomic_migration", True):
                yield editor
    for statement in editor.collected_sql:
        print(" ".join(statement.split()))


def postgres_schema(*targets):
    from django.db.migrations.loader import MigrationLoader
    from django.db.migrations.state import ProjectState

    loader = MigrationLoader(None)
    state = ProjectState()
    plan = {}
    for target in targets or [("telemetria", "0003_guard_insert")]:
        plan.update(dict.fromkeys(loader.graph.forwards_plan(target)))
    with postgres_editor() as editor:
        for app, name in plan:
            state = loader.get_migration(app, name).apply(state, editor)


if __name__ == "__main__":
    configure(sys.argv[1], Path(sys.argv[2]))
    if sys.argv[3:] == ["ddl"]:
        postgres_schema(("investigacion", "0004_research_guard"))
    elif sys.argv[3:] == ["projections"]:
        postgres_projections()
    else:
        exercise()
