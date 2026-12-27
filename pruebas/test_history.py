"""Migraciones e historial de T007 en bases desechables."""

from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from herramientas import postgresql as pg


@unittest.skipUnless(find_spec("django"), "Falta Django")
class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="history-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cluster = pg.Cluster(self.root)

    def scenario(self, engine, *args):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "pruebas.history_case", engine, self.root, *args],
            cwd=pg.ROOT, env={"PATH": os.defpath, "TMPDIR": str(self.root)},
            text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def prepare(self):
        if not find_spec("psycopg"):
            self.skipTest("Falta psycopg")
        try:
            pg.require("postgres")
            self.cluster.prepare()
        except pg.Unavailable as exc:
            self.skipTest(str(exc))

    def test_history_sqlite(self):
        self.assertIn("Luis mensaje-2 R 2", self.scenario("sqlite3"))

    def test_history_postgresql(self):
        self.prepare()
        try:
            pg.require("pg_ctl", "psql")
            pg.check_socket(self.cluster.home)
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.cluster.stop)
        self.cluster.start()
        self.assertIn("Luis mensaje-2 R 2", self.scenario("postgresql"))

    def test_history_single_user(self):
        import sqlparse

        self.prepare()
        schema = self.scenario("postgresql", "ddl")

        def execute(sql, error=None):
            result = subprocess.run(
                ["postgres", "--single", "-D", self.cluster.data, "postgres"],
                input=sql.strip() + "\n", capture_output=True, text=True, timeout=20,
                env={"PATH": os.defpath, "HOME": str(self.cluster.home), "LC_ALL": "C"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            if error:
                self.assertIn(error, result.stderr)
            else:
                self.assertNotIn("ERROR:", result.stderr)
            return result.stdout

        def check_projections(output):
            self.assertEqual(output.count('matches = "'), 2, output)
            self.assertEqual(output.count('matches = "t"'), 2, output)

        execute("BEGIN;\n" + schema + "COMMIT;")
        insert = ("INSERT INTO telemetria_questionevent "
                  "(event_id,project_id,question_id,version,text,author_id,origin,"
                  "rule_id,rule_version,reason,run_id) VALUES ")
        first = "('E1','01','P17',1,'¿Qué tarifa tiene la sede?','Ana','acta-1','R',1,'Alta',NULL)"
        second = ("('E2','01','P17',2,'¿Qué tarifa horaria tiene la sede?',"
                  "'Luis','mensaje-2','R',2,'Precisar unidad','ensayo-2')")
        history = ("SELECT concat_ws('|',event_id,project_id,question_id,version,text,author_id,"
                   "origin,rule_id,rule_version,reason,run_id,recorded_at AT TIME ZONE 'UTC') "
                   "FROM telemetria_questionevent ORDER BY version")
        execute(insert + first)
        original = execute(history)
        # Las proyecciones de V2 son legibles dentro de la transacción.
        # Tras el corte deben desaparecer junto con la versión, incluso al
        # reabrir el motor y reintentar con los mismos identificadores.
        project = self.scenario("postgresql", "projections")
        transient = execute(f"BEGIN;\n{insert}{second};\n{project}\nROLLBACK;")
        check_projections(transient)
        self.assertEqual(execute(history), original)
        self.assertIn('remaining = "0"', execute("SELECT count(*) AS remaining FROM investigacion_researchevent"))
        # Reintentar con los mismos identificadores. Leer las filas antes del
        # COMMIT y cotejarlas en otro proceso sin regenerar las proyecciones.
        snapshot = (f"{history};\n"
                    "SELECT to_jsonb(e) AS persisted_event FROM investigacion_researchevent e "
                    "ORDER BY to_jsonb(e);")
        confirmed = execute(f"BEGIN;\n{insert}{second};\n{project}\n{snapshot}\nCOMMIT;")
        check_projections(confirmed)
        accepted = execute(snapshot)

        def values(output, column):
            marker = f'{column} = "'
            return [line.partition(marker)[2] for line in output.splitlines() if marker in line]

        versions = values(accepted, "concat_ws")
        self.assertEqual(len(versions), 2, accepted)
        self.assertEqual(versions[:1], values(original, "concat_ws"))
        self.assertEqual(versions, values(confirmed, "concat_ws"))
        events = values(accepted, "persisted_event")
        self.assertTrue(events, accepted)
        self.assertEqual(events, values(confirmed, "persisted_event"))
        execute(insert + first, "duplicate key")
        execute(insert + second.replace("E2", "E3"), "unique_question_version")
        execute(insert + second.replace("E2", "E3").replace("P17", "P18"), "Versión incompleta")
        execute("UPDATE telemetria_questionevent SET text='Cambio'", "Historial inmutable")
        execute("DELETE FROM telemetria_questionevent", "Historial inmutable")
        candidate = first.replace("E1", "E7").replace("P17", "P18")
        execute(insert + candidate.replace("'Ana'", "chr(9) || chr(160)"), "Campo vacío")
        backdated = insert.replace("run_id)", "run_id,recorded_at)") + candidate[:-1] + ",'1980-01-01')"
        execute(backdated, "Fecha de registro")
        rows = execute(snapshot)
        self.assertEqual(rows, accepted)
        self.assertEqual(rows.count('concat_ws = "'), 2, rows)
        self.assertRegex(rows, r"E1\|01\|P17\|1\|¿Qué tarifa tiene la sede\?\|Ana\|acta-1\|R\|1\|Alta\|\d{4}-")
        self.assertRegex(rows, r"E2\|01\|P17\|2\|¿Qué tarifa horaria tiene la sede\?\|Luis\|mensaje-2\|R\|2\|Precisar unidad\|ensayo-2\|\d{4}-")
        # postgres --single recibe una línea por comando. Separar también las
        # sentencias de cada línea para no repetir la carga de movimientos.
        # Otro proceso debe obtener ambas proyecciones solo con lo persistido.
        queries = "\n".join(
            str(statement) for line in project.splitlines()
            for statement in sqlparse.parse(line) if statement.get_type() == "SELECT"
        )
        self.assertTrue(queries, "Faltan consultas de proyección para el reinicio")
        check_projections(execute(f"BEGIN READ ONLY;\n{queries}\nROLLBACK;"))
        self.assertEqual(execute(snapshot), accepted)

        # En monousuario solo se comprueba la secuencia de confirmaciones.
        # La disputa entre transacciones requiere test_history_postgresql.
        def revision(event, version):
            return insert + (f"('{event}','01','P17',{version},'Tarifa {event}',"
                             f"'Ana','acta','R',{version},'Revisión','ensayo-{event}')")

        execute(revision("E20", 3))
        execute(revision("E21", 4))
        committed = execute(history)
        execute(revision("E22", 4), "unique_question_version")
        self.assertEqual(execute(history), committed)
        execute(revision("E23", 5))
        self.assertEqual(execute(
            "SELECT string_agg(event_id, ',' ORDER BY version) AS events FROM telemetria_questionevent"
        ).count('events = "E1,E2,E20,E21,E23"'), 1)
