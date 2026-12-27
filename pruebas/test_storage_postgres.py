"""PostgreSQL monousuario y activación concurrente opcional por socket Unix privado."""
from importlib.util import find_spec
from pathlib import Path
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from uuid import UUID

from herramientas import postgresql as pg


def binding_lookup_sql():
    """Ejecutar en monousuario el SELECT de O10 con un vínculo válido y tres alterados."""
    from unittest.mock import patch
    from django.db import connection
    from psycopg.sql import Literal
    from kit.nucleo.envios import DeliveryScope
    from servidor.agentes.almacen_pendientes import DatabasePendingStore

    # Capturar el SELECT y sus parámetros sin abrir una conexión de red.
    with patch.object(connection, "cursor") as cursor:
        cursor.return_value.fetchmany.return_value = []
        DatabasePendingStore().lookup("E1", DeliveryScope("Vega", "01", "P17", "T1"), "D1")
    cursor.return_value.execute.assert_called_once()
    sql, params = cursor.return_value.execute.call_args.args
    statement = sql % tuple(Literal(value).as_string() for value in params)
    print("INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
          "text,author_id,origin,rule_id,rule_version,reason) VALUES "
          "('E2','01','P17',2,'¿Qué tarifa por hora?','Ana','acta','R',1,'Unidad');")
    print("INSERT INTO investigacion_delivery (receipt_id,delivery_id,agent_id,event_id,content) "
          "VALUES (repeat('7',32)::uuid,'D4','Vega','E1','17');")
    for change in ("", "agent_id='Sol'", "event_id='E2'", "receipt_id=repeat('7',32)::uuid"):
        print("SAVEPOINT original;")
        if change:
            print(f"UPDATE agentes_deliverybinding SET {change} WHERE delivery_id='D1';")
        print("SELECT concat_ws('|', acknowledged::text, (recorded=receipt_id)::text, matching::text) "
              f"AS identity_check FROM ({statement}) AS binding;")
        print("ROLLBACK TO original; RELEASE original;")


def attempt_lookup_sql():
    """Compilar la misma lectura de pendientes que usan los procesos de recuperación."""
    from psycopg.sql import Literal
    from servidor.investigacion.queue import pending_attempts

    for project, version in (("02", 1), ("01", 2), ("01", 1)):
        sql, params = pending_attempts(project, version).query.sql_with_params()
        statement = sql % tuple(Literal(value).as_string() for value in params)
        print(f"SELECT '{project}/V{version}|' || row_to_json(p)::text AS pending "
              f"FROM ({statement}) AS p;")


def schema(root, direction=None):
    from django.db.migrations.loader import MigrationLoader
    from pruebas.history_case import configure, postgres_editor, postgres_schema

    configure("postgresql", root,
              additional_apps=["servidor.conocimiento", "servidor.administracion", "servidor.agentes"])
    if direction == "binding-lookup":
        return binding_lookup_sql()
    if direction == "attempt-lookup":
        return attempt_lookup_sql()
    topics = ("administracion", "0007_research_topics")
    if direction and direction != "with-bindings":
        loader = MigrationLoader(None)
        prefix, _, direction = direction.rpartition("-")
        target = {"": topics, "document": ("administracion", "0008_source_document"),
                  "report": ("administracion", "0009_source_report_consent"),
                  "agent-report": ("agentes", "0006_agent_report_consent"),
                  "agent-prompt": ("agentes", "0007_agent_report_prompt"),
                  "binding": ("agentes", "0008_delivery_binding"),
                  "attempt": ("agentes", "0009_founder_attempt")}[prefix]
        migration = loader.get_migration(*target)
        step = {"forward": migration.apply, "reverse": migration.unapply}[direction]
        # Ambos sentidos de Django reciben el estado anterior a la migración.
        with postgres_editor() as editor:
            step(loader.project_state(target, at_end=False), editor)
        return
    agents = "0008_delivery_binding" if direction == "with-bindings" else "0005_founder_usage"
    postgres_schema(("conocimiento", "0001_initial"), ("investigacion", "0004_research_guard"),
                    topics, ("agentes", agents))


@unittest.skipUnless(find_spec("django") and find_spec("psycopg"), "Faltan Django o psycopg")
class StoragePostgresTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="storage-pg-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cluster = pg.Cluster(self.root)
        try:
            pg.require("postgres")
            self.cluster.prepare()
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.execute(self.ddl())

    def ddl(self, *args, rollback=False):
        ddl = subprocess.run(
            [sys.executable, "-B", "-m", "pruebas.test_storage_postgres", self.root, *args],
            cwd=pg.ROOT, env={"PATH": os.defpath}, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(ddl.returncode, 0, ddl.stderr)
        return "BEGIN;\n" + ddl.stdout + ("ROLLBACK;" if rollback else "COMMIT;")

    def execute(self, sql, error=None):
        # Cada consulta abre y cierra el motor monousuario, sin conexión al entorno de ensayo.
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

    def concurrent_case(self, name):
        """Reutilizar el esquema instalado una sola vez por setUp, sin escuchar en TCP."""
        try:
            started = self.cluster.start()
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        self.assertTrue(started)
        self.addCleanup(self.cluster.stop)
        trial = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_storage_postgres",
             self.root, name], cwd=pg.ROOT, text=True, capture_output=True, timeout=35,
            env={"PATH": os.defpath, "TMPDIR": str(self.root), "HOME": str(self.cluster.home)},
        )
        self.assertEqual(trial.returncode, 0, trial.stderr)

    def test_activation_concurrent(self):
        self.concurrent_case("activate-concurrent")

    def test_agent_schema_concurrent(self):
        self.concurrent_case("agent-schema-concurrent")

    def test_activation_single_user(self):
        from servidor.administracion.configuracion import effective_settings

        root = ("INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
                "text,author_id,origin,rule_id,rule_version,reason) VALUES "
                "('{}','{}','P1',1,'¿Cuál es el precio?','admin-1','alta','predeterminada',1,'Alta')")
        self.execute(root.format("E1", "01"))
        payload = json.dumps(effective_settings(), ensure_ascii=False).replace("'", "''")
        project = ("INSERT INTO administracion_project (project_id,root_id,settings_snapshot,context) "
                   "VALUES ('{}','{}','{}','')")
        self.execute(project.format("02", "E1", payload), "Registro histórico protegido")
        self.execute(project.format("01", "E1", payload))
        # El esquema protege P1 V1 por proyecto. El intento lo resuelve activate.
        self.execute(root.format("E2", "01"), "unique_question_version")
        self.execute(project.format("01", "E1", payload), "duplicate key")
        opening = ("INSERT INTO investigacion_researchevent "
                   "(uid,project_id,sequence,event_id,kind,actor_id,rule_id,rule_version,reason,data) VALUES "
                   "('{}','{}',1,'{}','round.start','sistema','R',1,'Inicio','{{}}')")
        self.execute(opening.format("1" * 32, "01", "E1"))
        # Un conflicto al final del alta debe revertir también P1 y el proyecto.
        # Reabrir el motor y repetir los mismos identificadores prueba la reversión.
        second = ";\n".join((root.format("E2", "02"), project.format("02", "E2", payload),
                             opening.format("2" * 32, "02", "E2")))
        duplicate = opening.format("3" * 32, "02", "E2")
        self.execute(f"BEGIN;\n{second};\n{duplicate};\nROLLBACK;", "research_event_sequence")
        self.execute(f"BEGIN;\n{second};\nCOMMIT;")
        roots = self.execute(
            "SELECT concat_ws('|',p.project_id,p.root_id,q.event_id,r.event_id,r.sequence,r.kind) AS root_pair "
            "FROM administracion_project p JOIN telemetria_questionevent q USING(project_id) "
            "LEFT JOIN investigacion_researchevent r USING(project_id) "
            "WHERE q.question_id='P1' AND q.version=1 ORDER BY p.project_id"
        )
        self.assertEqual(re.findall(r'root_pair = "([^"]+)"', roots),
                         ["01|E1|E1|E1|1|round.start", "02|E2|E2|E2|1|round.start"])
        self.execute("UPDATE administracion_project SET context='otro'", "Registro histórico protegido")
        self.execute("DELETE FROM administracion_project", "Registro histórico protegido")
        row = self.execute(
            "SELECT concat_ws('|',project_id,root_id,settings_snapshot->'template'->>'id',"
            "settings_snapshot->'budget'->'daily_founder_tokens') FROM administracion_project"
        )
        self.assertIn('01|E1|predeterminada|null', row)
        # La clasificación puede agregarse a una activación previa sin tocar la raíz.
        self.execute("INSERT INTO administracion_researchtopic (code,title,title_en) "
                     "VALUES ('salas','Salas','Rooms')")
        self.execute("INSERT INTO administracion_projecttopic (project_id,topic_id) VALUES ('01','salas')")
        row = self.execute(
            "SELECT concat_ws('|',p.root_id,t.title,t.title_en) FROM administracion_project p "
            "JOIN administracion_projecttopic link ON link.project_id=p.project_id "
            "JOIN administracion_researchtopic t ON link.topic_id=t.code"
        )
        self.assertIn("E1|Salas|Rooms", row)

    def seed_topic_history(self):
        """Dos proyectos anteriores a 0007. La fuente sigue ligada a la primera versión de P17."""
        self.execute(
            "INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
            "text,author_id,origin,rule_id,rule_version,reason) VALUES "
            "('E1','01','P1',1,'Sala','Ana','Alta','R',1,'Inicio'),"
            "('E2','02','P1',1,'Archivo','Ana','Alta','R',1,'Sin ronda'),"
            "('E3','01','P17',1,'¿Precio?','Mar','Acta','R',1,'Tarifa'),"
            "('E4','01','P17',2,'¿Precio por hora?','Mar','Acta','R',1,'Unidad');\n"
            "INSERT INTO administracion_project (project_id,root_id,settings_snapshot,context) VALUES "
            """('01','E1','{"rule":1}','Sede'),('02','E2','{"rule":2}','Antigua');\n"""
            "INSERT INTO investigacion_researchevent "
            "(uid,project_id,sequence,event_id,kind,actor_id,rule_id,rule_version,reason,data) VALUES "
            "('11111111111111111111111111111111','01',1,'E1','round.start','Ana','R',1,'Inicio','{}'),"
            "('22222222222222222222222222222222','01',2,'E3','round.start','Mar','R',1,'Tarifa','{}');\n"
            "INSERT INTO administracion_publicsource (contribution_id,event_id,citation,passage,public_credit) "
            "VALUES ('33333333333333333333333333333333','E3','Acta de 2029','12 EUR','Luz');\n"
            "INSERT INTO administracion_sourceauthor (source_id,digest) "
            "SELECT contribution_id,repeat('a',64) FROM administracion_publicsource;\n"
            "INSERT INTO administracion_sourcereview (id,source_id,revision,reviewer_id,status,reason) "
            "SELECT 1,contribution_id,1,'Mar','Hace falta una aclaración','Unidad' FROM administracion_publicsource;\n"
            "INSERT INTO administracion_sourcereviewnote (review_id,private_reason) VALUES (1,'Nota reservada');\n"
            "INSERT INTO administracion_sourceclarification (review_id,text) VALUES (1,'Por hora');"
        )

    def test_topic_migration_single_user(self):
        """0006 con datos, 0007 con clasificaciones, vuelta a 0006 y nueva actualización."""
        reverse, forward = self.ddl("reverse"), self.ddl("forward")

        def check_schema(present):
            tables = self.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' AND "
                "tablename IN ('administracion_projecttopic','administracion_researchtopic')"
            )
            self.assertEqual(tables.count('tablename = "'), 2 if present else 0, tables)
            if present:
                counts = self.execute(
                    "SELECT concat_ws('|', (SELECT count(*) FROM administracion_researchtopic), "
                    "(SELECT count(*) FROM administracion_projecttopic))"
                )
                self.assertIn('concat_ws = "0|0"', counts)

        def history():
            # Leer todas las columnas, incluidas las fechas. El orden de las filas es estable.
            tables = ("administracion_project", "telemetria_questionevent", "administracion_publicsource",
                      "administracion_sourceauthor", "administracion_sourcereview",
                      "administracion_sourcereviewnote", "administracion_sourceclarification",
                      "investigacion_researchevent")
            sql = "\n".join(
                f"SELECT encode(convert_to(row_to_json(t)::text,'UTF8'),'hex') AS item FROM {table} t ORDER BY t.*;"
                for table in tables
            )
            result = self.execute(sql)
            return [json.loads(bytes.fromhex(value)) for value in re.findall(r'item = "([0-9a-f]+)"', result)]

        self.execute(reverse)
        check_schema(False)
        self.seed_topic_history()
        before = history()
        self.assertEqual(len(before), 13)
        self.execute(forward)
        check_schema(True)
        self.assertEqual(history(), before)

        def check_links(expected):
            rows = self.execute(
                "SELECT concat_ws('|',project_id,topic_id) FROM administracion_projecttopic ORDER BY project_id"
            )
            self.assertEqual(re.findall(r'concat_ws = "([^"]+)"', rows), expected)
            self.assertEqual(history(), before)

        self.execute("INSERT INTO administracion_researchtopic (code,title,title_en) "
                     "VALUES ('salas','Salas','Rooms'),('archivo','Archivo','');\n"
                     "INSERT INTO administracion_projecttopic (project_id,topic_id) "
                     "VALUES ('01','salas'),('02','archivo')")
        original = ["01|salas", "02|archivo"]
        check_links(original)
        self.execute("INSERT INTO administracion_projecttopic (project_id,topic_id) VALUES ('01','archivo')",
                     "duplicate key")
        self.execute("UPDATE administracion_projecttopic SET topic_id='ausente' WHERE project_id='01'",
                     "foreign key")
        check_links(original)
        move = "UPDATE administracion_projecttopic SET topic_id='archivo' WHERE project_id='01'"
        trial = self.execute(f"BEGIN;\n{move} RETURNING topic_id;\nROLLBACK;")
        self.assertIn('topic_id = "archivo"', trial)
        check_links(original)
        self.execute(move)
        check_links(["01|archivo", "02|archivo"])
        self.execute("UPDATE administracion_projecttopic SET topic_id='salas' WHERE project_id='01'")
        check_links(original)
        self.execute("DELETE FROM administracion_projecttopic WHERE project_id='01'")
        check_links(["02|archivo"])

        self.execute(reverse)
        check_schema(False)
        self.assertEqual(history(), before)
        self.execute(forward)
        check_schema(True)
        self.assertEqual(history(), before)

    def test_source_document_single_user(self):
        """Una referencia previa conserva sus datos y la protección de solo inserción."""
        self.seed_topic_history()
        fields = "contribution_id,event_id,citation,passage,public_credit,received_at"
        history = f"SELECT concat_ws('|',{fields}) FROM administracion_publicsource"
        before = self.execute(history)
        forward = self.ddl("document-forward")
        # Interrumpir la instalación de 0008 antes de confirmar y repetirla.
        self.execute(self.ddl("document-forward", rollback=True))
        self.assertEqual(self.execute(history), before)
        self.assertIn('count = "0"', self.execute(
            "SELECT count(*) FROM information_schema.columns WHERE table_name='administracion_publicsource' "
            "AND column_name IN ('document_title','issuer')"))
        self.execute(forward)
        self.assertEqual(self.execute(history), before)
        self.assertIn('count = "1"', self.execute(
            "SELECT count(*) FROM administracion_publicsource WHERE document_title IS NULL AND issuer IS NULL"))
        self.execute("UPDATE administracion_publicsource SET issuer='Otra'", "Registro histórico protegido")
        self.execute(self.ddl("document-reverse"))
        self.assertEqual(self.execute(history), before)
        self.execute(forward)
        self.execute(
            "INSERT INTO administracion_publicsource (contribution_id,event_id,citation,passage,public_credit,"
            "document_title,issuer) SELECT '22222222222222222222222222222222',event_id,'https://sede.example/anexo',"
            "'','','Anexo','Sede' FROM administracion_publicsource")
        self.assertIn("Anexo|Sede", self.execute(
            "SELECT concat_ws('|',document_title,issuer) FROM administracion_publicsource"))
        self.assertEqual(
            self.execute(history + " WHERE contribution_id='33333333333333333333333333333333'"), before)
        self.assertIn('count = "1"', self.execute(
            "SELECT count(*) FROM administracion_publicsource WHERE contribution_id='22222222222222222222222222222222' "
            "AND document_title='Anexo' AND issuer='Sede'"))
        self.assertIn('count = "2"', self.execute(
            "SELECT count(*) FROM administracion_publicsource"))
        self.execute("DELETE FROM administracion_publicsource", "Registro histórico protegido")

    def test_source_report_single_user(self):
        """La retirada de un contacto no altera la autoría ni exige permiso sobre el historial."""
        self.seed_topic_history()
        self.execute(self.ddl("document-forward"))
        history = ("SELECT concat_ws('|',a.source_id,a.digest,a.registered_at,p.citation,p.public_credit) "
                   "FROM administracion_sourceauthor a JOIN administracion_publicsource p "
                   "ON a.source_id=p.contribution_id")
        before = self.execute(history)
        self.execute("INSERT INTO administracion_sourceauthor (source_id,digest) "
                     "SELECT source_id,repeat('b',64) FROM administracion_sourceauthor", "duplicate key")
        self.execute("INSERT INTO administracion_sourceauthor (source_id,digest) "
                     "VALUES ('44444444444444444444444444444444',repeat('b',64))", "foreign key")
        forward = self.ddl("report-forward")
        self.execute(forward)
        table = "administracion_sourcereportconsent"
        self.assertIn('count = "0"', self.execute(f"SELECT count(*) FROM {table}"))
        insert = (f"INSERT INTO {table} (author_id,email) "
                  "SELECT source_id,'lector@example.org' FROM administracion_sourceauthor")
        self.execute(insert)
        self.execute(insert, "duplicate key")
        self.execute(f"INSERT INTO {table} (author_id,email) VALUES ('{'9' * 32}','sin.autor@example.org')",
                     "foreign key")
        self.execute(f"DELETE FROM {table}")
        self.assertIn('count = "0"', self.execute(f"SELECT count(*) FROM {table}"))
        self.assertEqual(self.execute(history), before)
        self.execute("DELETE FROM administracion_sourceauthor", "Registro histórico protegido")
        self.execute(self.ddl("report-reverse"))
        self.assertEqual(self.execute(history), before)
        self.execute(forward)
        self.assertIn('count = "0"', self.execute(f"SELECT count(*) FROM {table}"))

    def test_agent_report_single_user(self):
        """Una dirección compartida admite bajas independientes sin tocar el historial."""
        self.seed_topic_history()
        history = "SELECT concat_ws('|',uid,sequence,actor_id,data) FROM investigacion_researchevent"
        before = self.execute(history)
        forward = self.ddl("agent-report-forward")
        self.execute(forward)
        table = "agentes_agentreportconsent"
        self.assertIn('count = "0"', self.execute(f"SELECT count(*) FROM {table}"))
        insert = f"INSERT INTO {table} (agent_id,email) VALUES (repeat('a',64),'sol@example.org')"
        self.execute(insert)
        self.execute(insert.replace("sol@", "luz@"), "duplicate key")
        self.execute(insert.replace("'a'", "'b'"))
        # La consulta temporal se puede instalar y revertir sin tocar
        # ninguna de las dos solicitudes ya confirmadas en 0006.
        prompt = "agentes_agentreportprompt"
        prompts = self.ddl("agent-prompt-forward")
        undo = self.ddl("agent-prompt-reverse")
        self.execute(prompts)
        self.execute(f"INSERT INTO {prompt} (agent_id) VALUES (repeat('a',64)),(repeat('a',64))")
        self.assertIn('count = "2"', self.execute(f"SELECT count(DISTINCT id) AS count FROM {prompt}"))
        self.execute(undo)
        self.execute(prompts)
        self.assertIn('count = "0"', self.execute(f"SELECT count(*) FROM {prompt}"))
        self.assertIn('count = "2"', self.execute(f"SELECT count(*) FROM {table} WHERE email='sol@example.org'"))
        self.execute(undo)
        self.execute(f"DELETE FROM {table} WHERE agent_id=repeat('a',64)")
        self.assertIn('count = "1"', self.execute(
            f"SELECT count(*) FROM {table} WHERE agent_id=repeat('b',64) AND requested_at IS NOT NULL"))
        self.execute(self.ddl("agent-report-reverse"))
        self.execute(forward)
        self.assertIn('count = "0"', self.execute(f"SELECT count(*) FROM {table}"))
        self.assertEqual(self.execute(history), before)

    def test_source_clarification_single_user(self):
        guard = "Registro histórico protegido"
        source = "1" * 32
        other = "2" * 32
        self.execute(
            "INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
            "text,author_id,origin,rule_id,rule_version,reason) VALUES "
            "('E1','01','P17',1,'Tarifa','Ana','acta','R',1,'Alta')"
        )
        self.execute("INSERT INTO administracion_publicsource "
                     "(contribution_id,event_id,citation,passage,public_credit) "
                     f"VALUES ('{source}','E1','Acta','',''),('{other}','E1','Anexo','','')")
        self.execute("INSERT INTO administracion_sourceauthor (source_id,digest) "
                     f"VALUES ('{source}',repeat('a',64)),('{other}',repeat('b',64))")
        self.execute("DELETE FROM administracion_sourceauthor", guard)
        self.execute("UPDATE administracion_sourceauthor SET digest='otro'", guard)
        review = ("INSERT INTO administracion_sourcereview (id,source_id,revision,reviewer_id,status,reason) "
                  "VALUES ({},'{}',{},'admin-1','{}','Fecha del anexo')")
        self.execute(review.format(1, source, 1, "En revisión"))
        note = "INSERT INTO administracion_sourcereviewnote (review_id,private_reason) VALUES (1,'{}')"
        self.execute(note.format("  "), guard)
        self.execute(note.format("Justificación privada"))
        self.execute(note.format("Otra"), "duplicate key")
        self.execute("UPDATE administracion_sourcereviewnote SET private_reason='Otra'", guard)
        self.execute("DELETE FROM administracion_sourcereviewnote", guard)
        statement = "INSERT INTO administracion_sourceclarification (review_id,text) VALUES ({},'2030')"
        self.execute(statement.format(1), guard)
        self.execute(review.format(2, other, 1, "Hace falta una aclaración"))
        self.execute(review.format(3, source, 2, "Hace falta una aclaración"))
        self.execute(statement.format(2))
        self.execute(statement.format(2), "duplicate key")
        self.execute(review.format(4, other, 2, "Hace falta una aclaración"))
        self.execute(review.format(5, source, 3, "Hace falta una aclaración"))
        self.execute(statement.format(3), guard)
        self.execute(statement.format(5))
        self.execute(statement.format(5), "duplicate key")
        self.execute(statement.format(4))
        self.execute(statement.format(4), "duplicate key")
        self.execute("UPDATE administracion_sourceclarification SET text='2031'", guard)
        self.execute("DELETE FROM administracion_sourceclarification", guard)
        rows = self.execute(
            "SELECT concat_ws('|',r.source_id,r.revision,c.text) "
            "FROM administracion_sourceclarification c "
            "JOIN administracion_sourcereview r ON r.id=c.review_id ORDER BY r.source_id,r.revision"
        )
        self.assertEqual(re.findall(r'concat_ws = "([^"]+)"', rows),
                         [f"{UUID(source)}|3|2030", f"{UUID(other)}|1|2030", f"{UUID(other)}|2|2030"])

    def seed_usage(self):
        self.execute(
            "INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
            "text,author_id,origin,rule_id,rule_version,reason) VALUES "
            "('E1','01','P1',1,'Tarifa','Ana','acta','R',1,'Alta')"
        )
        key = "7" * 32
        self.execute("INSERT INTO investigacion_researchevent "
                     "(uid,project_id,sequence,event_id,kind,actor_id,rule_id,rule_version,reason,data)"
                     f" VALUES ('{key}','01',1,'E1','market.reserve','Vega','R',1,'Ensayo','{{}}')")
        insert = ("INSERT INTO agentes_usagereport (reservation_id,agent_id,run_id,revision,state,"
                  f"tokens,source,final,corrected) VALUES ('{key}','Vega','ejemplo',")
        self.execute(insert + "1,'estimated',6000,'kit',false,false)")
        founder_key = "8" * 32
        self.execute("INSERT INTO investigacion_researchevent "
                     "(uid,project_id,sequence,event_id,kind,actor_id,rule_id,rule_version,reason,data)"
                     f" VALUES ('{founder_key}','01',2,'E1','market.reserve','Atlas','R',1,'Fondo',"
                     "'{\"founder\":true}')")
        return insert, insert.replace(key, founder_key).replace("'Vega'", "'Atlas'")

    def test_usage_single_user(self):
        insert, founder = self.seed_usage()
        self.execute(insert + "3,'measured',5400,'environment',true,false)", "Registro histórico protegido")
        self.execute(insert + "2,'measured',5400,'environment',true,false)")
        self.execute(insert + "3,'measured',4800,'environment',true,false)", "Registro histórico protegido")
        self.execute(insert + "3,'measured',4800,'environment',true,true)")
        self.execute(founder + "1,'measured',120,'environment',true,false)", "Se requiere una reserva voluntaria")
        self.execute("UPDATE agentes_usagereport SET tokens=0", "Registro histórico protegido")
        self.execute("DELETE FROM agentes_usagereport", "Registro histórico protegido")
        self.assertIn("3|4800", self.execute(
            "SELECT concat_ws('|',revision,tokens) FROM agentes_usagereport ORDER BY revision DESC LIMIT 1"
        ))

    def test_usage_periods_single_user(self):
        """La última revisión se elige por ejecución incluso con el mismo titular."""
        insert, _ = self.seed_usage()
        second = "9" * 32
        self.execute("INSERT INTO investigacion_researchevent "
                     "(uid,project_id,sequence,event_id,kind,actor_id,rule_id,rule_version,reason,data)"
                     f" VALUES ('{second}','01',3,'E1','market.reserve','Vega','R',1,'Otro periodo','{{}}')")
        other = insert.replace("7" * 32, second).replace("'ejemplo'", "'periodo-b'")
        self.execute(other + "1,'estimated',4000,'kit',false,false)")
        self.execute(insert + "2,'measured',5400,'environment',true,false)")
        for latest, expected in (
                (False, ["ejemplo|2|5400", "ejemplo|1|6000", "periodo-b|1|4000"]),
                (True, ["ejemplo|2|5400", "periodo-b|1|4000"])):
            distinct = "DISTINCT ON (run_id)" if latest else ""
            rows = self.execute(
                f"SELECT {distinct} concat_ws('|',run_id,revision,tokens) AS sample "
                "FROM agentes_usagereport WHERE agent_id='Vega' ORDER BY run_id,revision DESC")
            self.assertEqual(re.findall(r'sample = "([^"]*)"', rows), expected, rows)

    def test_usage_reference_rollback_single_user(self):
        """Un uso fundador mal referenciado revierte también la revisión voluntaria."""
        volunteer, founder = self.seed_usage()
        self.execute("INSERT INTO agentes_founderevent(sequence,kind,actor_id,reason,data) VALUES "
                     """(1,'connect','admin-1','Ensayo','{"at":0,"daily_tokens":1000}'),"""
                     """(2,'start','Atlas','Reserva','{"at":1,"run_id":"r1","reserved_tokens":120}')""")

        def snapshot():
            sql = """
                SELECT encode(convert_to(json_build_object(
                  'usage', (SELECT json_agg(u ORDER BY revision) FROM agentes_usagereport u),
                  'events', (SELECT json_agg(e ORDER BY sequence) FROM investigacion_researchevent e),
                  'fund', (SELECT json_agg(f) FROM agentes_founderfund f),
                  'book', (SELECT json_agg(b ORDER BY sequence) FROM agentes_founderevent b)
                )::text,'UTF8'),'hex') AS snapshot
            """
            value, = re.findall(r'snapshot = "([0-9a-f]+)"', self.execute(" ".join(sql.split())))
            records = json.loads(bytes.fromhex(value))
            # Un solo día y una reserva sin liquidación en el libro de ensayo.
            config, start = records["book"]
            self.assertEqual(config["data"]["daily_tokens"] - start["data"]["reserved_tokens"], 880)
            return records

        before = snapshot()
        original, = before["usage"]
        self.assertEqual((original["revision"], original["tokens"], original["final"], original["corrected"]),
                         (1, 6000, False, False))
        result = self.execute(
            "BEGIN;\n" + volunteer + "2,'measured',5400,'environment',true,false) "
            "RETURNING concat_ws('|',agent_id,revision,tokens) AS written;\n"
            + founder + "1,'measured',120,'environment',true,false);\nCOMMIT;",
            "Se requiere una reserva voluntaria")
        self.assertIn('written = "Vega|2|5400"', result)
        self.assertEqual(snapshot(), before)

    def test_attempt_single_user(self):
        for step in ("agent-report", "agent-prompt", "binding", "attempt"):
            self.execute(self.ddl(step + "-forward"))
        insert = ("INSERT INTO agentes_founderattempt(project_id,event_id,target_version,task_id,"
                  "task_version,request_id,holder_id,run_id,reservation_id,session_id,execution_id,"
                  "permission_sequence,state) VALUES ")
        self.execute(insert + "('01','E1','V1','T1','V1','Q1','Atlas','R1','A1','S1','X1',2,'enviando')")
        for field, values in (("request_id", ("Q1", "R2", "A2")), ("run_id", ("Q2", "R1", "A2")),
                              ("reservation_id", ("Q2", "R2", "A1"))):
            other = "('02','E2','V1','T2','V1','{}','Nara','{}','{}','S2','X2',2,'reservado')"
            self.execute(insert + other.format(*values), f"agentes_founderattempt_{field}_key")
        self.execute(insert + "('01','E1','V1','T1','V1','Q2','Atlas','R2','A2','S2','X2',2,'reservado')",
                     "unique_founder_attempt_target")
        update = ("UPDATE agentes_founderattempt SET state='completado',response='{}',receipt='{}' "
                  "WHERE request_id='Q1'")
        self.execute("BEGIN;\n" + update + ";\nROLLBACK;")
        read = "SELECT concat_ws('|',request_id,state,receipt::text) FROM agentes_founderattempt"
        self.assertIn('Q1|enviando"', self.execute(read))
        self.execute(update)
        self.assertIn('Q1|completado|{}', self.execute(read))
        # Proyectos distintos en V1 y una V2 en el primero. Un acuse por sí
        # solo no saca la reserva de la lectura de pendientes de medición.
        self.execute(insert + "('02','E2','V1','T2','V1','Q2','Nara','R2','A2','S2','X2',2,'incierto'),"
                     "('01','E3','V2','T3','V1','Q3','Atlas','R3','A3','S3','X3',3,'reservado')")
        lookup = self.ddl("attempt-lookup")

        def pending():
            result = self.execute(lookup)
            return [(scope, json.loads(data)) for scope, data in
                    re.findall(r'pending = "([^|]+)\|(\{.*\})"', result)]

        expected = [(scope, dict(request_id=f"Q{i}", event_id=f"E{i}", execution_id=f"X{i}",
                                 run_id=f"R{i}", state=state))
                    for i, scope, state in ((2, "02/V1", "incierto"), (3, "01/V2", "reservado"),
                                            (1, "01/V1", "completado"))]
        self.assertEqual(pending(), expected)
        usage = json.dumps(dict(source="adapter", state="measured", input_tokens=4, cache_tokens=1, output_tokens=7))
        measure = f"UPDATE agentes_founderattempt SET reconciled_at=now(), usage='{usage}' WHERE request_id='Q1'"
        self.execute(f"BEGIN;\n{measure};\nROLLBACK;")
        self.assertEqual(pending(), expected)
        self.execute(measure)
        self.assertEqual(pending(), expected[:2])
        # Dos entregas inciertas en la misma versión. Al medir solo Q4,
        # Q2 sigue pendiente aunque ambas conserven el estado incierto.
        self.execute(insert + "('02','E2','V1','T2','V1','Q4','Iris','R4','A4','S4','X2',2,'incierto')")
        fourth = ("02/V1", dict(expected[0][1], request_id="Q4", run_id="R4"))
        self.assertEqual(pending(), [expected[0], fourth, expected[1]])
        self.execute(f"UPDATE agentes_founderattempt SET reconciled_at=now(), usage='{usage}' WHERE request_id='Q4'")
        self.assertEqual(pending(), expected[:2])
        self.assertIn('Q4|incierto"', self.execute(read))

    def test_founder_single_user(self):
        self.assertIn("fondo=1", self.execute("SELECT concat('fondo=',id) FROM agentes_founderfund"))
        self.execute("INSERT INTO agentes_founderfund(id) VALUES(2)", "one_founder_fund")
        command = ("INSERT INTO agentes_founderevent(sequence,kind,actor_id,reason,data) VALUES "
                   "(1,'fund.configure','admin-1','Ensayo','{}')")
        self.execute(command)
        self.execute(command.replace("(1,", "(3,"), "Registro histórico protegido")
        self.execute("DELETE FROM agentes_founderevent", "Registro histórico protegido")
        self.execute("UPDATE agentes_founderevent SET reason='otro'", "Registro histórico protegido")
        self.execute(command.replace("(1,", "(2,"))

    def test_study_single_user(self):
        from servidor.telemetria.protocolo import canonical_protocol, example_protocol

        self.execute(
            "INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
            "text,author_id,origin,rule_id,rule_version,reason) VALUES "
            "('E1','01','P17',1,'¿Cuál es el precio?','Ana','acta','R',1,'Alta')"
        )

        def insert(revision, version):
            doc = example_protocol()
            doc["study_protocol_version"] = f"obs-{version}"
            data = canonical_protocol(doc).decode().replace("'", "''")
            return ("INSERT INTO telemetria_studyprotocol "
                    "(project_id,revision,version,document,author_id,reason,affected_questions,"
                    f"changed_analyses) VALUES ('01',{revision},'obs-{version}','{data}',"
                    "'Ana','motivo','[\"P17\"]','duración')")

        self.execute(insert(1, 1))
        self.execute(insert(3, 3), "Protocolo inmutable")
        self.execute(insert(2, 2).replace("E1", "E9"), "Protocolo inmutable")
        self.execute(insert(2, 2).replace('["E1"]', '["E1"],"event_ids":["E1"]'),
                     "Protocolo inmutable")
        self.execute(insert(2, 2).replace("'Ana'", "''"), "Protocolo inmutable")
        self.execute(insert(2, 2))
        self.execute(insert(3, 2), "study_version")
        self.execute("DELETE FROM telemetria_studyprotocol", "Protocolo inmutable")
        self.execute("UPDATE telemetria_studyprotocol SET author_id='Otro'", "Protocolo inmutable")
        rows = self.execute("SELECT concat_ws('|',version,author_id) FROM telemetria_studyprotocol")
        for revision in (1, 2):
            self.assertEqual(rows.count(f"obs-{revision}|Ana"), 1, rows)

    def test_delivery_binding_single_user(self):
        """Dos entregas del mismo agente conservan sesiones y recibos distintos."""
        self.execute(self.ddl("agent-report-forward"))
        self.execute("INSERT INTO agentes_agentreportconsent (agent_id,email) "
                     "VALUES (repeat('c',64),'agente@example.org')")
        self.execute(self.ddl("agent-prompt-forward"))
        self.execute("INSERT INTO agentes_agentreportprompt (agent_id) VALUES (repeat('c',64))")
        # Interrumpir la instalación de 0008 antes de confirmar y repetirla.
        # La reversión de una migración ya confirmada necesita una conexión
        # Django para ejecutar protect_bindings en concurrent_agent_schema.
        for rollback in (True, False):
            self.execute(self.ddl("binding-forward", rollback=rollback))
            exists = self.execute("SELECT to_regclass('public.agentes_deliverybinding') IS NOT NULL AS present")
            self.assertIn('present = "f"' if rollback else 'present = "t"', exists)
            if not rollback:
                self.assertIn('count = "0"', self.execute("SELECT count(*) FROM agentes_deliverybinding"))
            for table in ("agentes_agentreportconsent", "agentes_agentreportprompt"):
                self.assertIn('count = "1"', self.execute(
                    f"SELECT count(*) FROM {table} WHERE agent_id=repeat('c',64)"))
        self.execute(
            "INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
            "text,author_id,origin,rule_id,rule_version,reason) VALUES "
            "('E1','01','P17',1,'¿Cuál es el precio?','Ana','acta','R',1,'Alta')")
        self.execute(
            "INSERT INTO investigacion_delivery (receipt_id,delivery_id,agent_id,event_id,content,tokens) "
            f"VALUES ('{'9' * 32}','D1','Vega','E1','15',420), ('{'8' * 32}','D2','Vega','E1','16',430)")

        def bind(uid, receipt, session, *, event="E1", acknowledged=False, error=None):
            value = f"'{receipt * 32}'" if receipt else "NULL"
            self.execute(
                "INSERT INTO agentes_deliverybinding (delivery_id,event_id,agent_id,task_id,"
                "session_id,delivery_sha256,receipt_id,acknowledged) VALUES "
                f"('{uid}','{event}','Vega','T1','{session}',repeat('a',64),{value},{acknowledged})", error)

        bind("D1", "9", "S1")
        bind("D1", "8", "S2", error="duplicate key")
        bind("D2", "9", "S2", error="duplicate key")
        bind("D2", "8", "S2", event="E9", error="foreign key")
        bind("D2", "7", "S2", error="foreign key")
        bind("D2", None, "S2", acknowledged=True, error="pending_ack_requires_receipt")
        bind("D2", "8", "S2", acknowledged=True)
        bind("D3", None, "S3")

        def complete_bindings(*, rollback=False):
            sql = ("SELECT encode(convert_to(json_agg(b ORDER BY b.delivery_id)::text,'UTF8'),'hex') AS bindings "
                   "FROM agentes_deliverybinding b WHERE b.delivery_id IN ('D1','D2')")
            if rollback:
                sql = f"BEGIN;\n{ack};\n{sql};\nROLLBACK;"
            value, = re.findall(r'bindings = "([0-9a-f]+)"', self.execute(sql))
            return json.loads(bytes.fromhex(value))

        ack = "UPDATE agentes_deliverybinding SET acknowledged=true WHERE delivery_id='D1'"
        lookup = self.ddl("binding-lookup", rollback=True)

        def check_lookup(acknowledged):
            # Titular y versión ajenos conservan el UUID. Otro recibo tampoco concuerda con D1.
            flags = re.findall(r'identity_check = "([^"]*)"', self.execute(lookup))
            self.assertEqual(flags, [f"{acknowledged}|{pair}" for pair in
                                     ("true|true", "true|false", "true|false", "false|false")])

        before = complete_bindings()
        self.assertEqual([(row["delivery_id"], row["acknowledged"]) for row in before],
                         [("D1", False), ("D2", True)])
        expected = [dict(before[0], acknowledged=True), before[1]]
        self.assertEqual(complete_bindings(rollback=True), expected)
        self.assertEqual(complete_bindings(), before)
        check_lookup("false")
        self.execute(ack)
        check_lookup("true")
        self.assertEqual(complete_bindings(), expected)
        rows = self.execute(
            "SELECT concat_ws('|',b.delivery_id,b.session_id,b.event_id,coalesce(d.delivery_id,'-'),"
            "b.acknowledged::text) FROM agentes_deliverybinding b "
            "LEFT JOIN investigacion_delivery d ON b.receipt_id=d.receipt_id")
        for expected in ("D1|S1|E1|D1|true", "D2|S2|E1|D2|true", "D3|S3|E1|-|false"):
            self.assertEqual(rows.count(expected), 1, rows)
        for session, expected in (("S1", "D1|D1|true"), ("S2", "D2|D2|true"), ("S3", "D3|-|false")):
            selected = self.execute(
                "SELECT concat_ws('|',b.delivery_id,coalesce(d.delivery_id,'-'),b.acknowledged::text) AS binding "
                "FROM agentes_deliverybinding b LEFT JOIN investigacion_delivery d ON b.receipt_id=d.receipt_id "
                f"WHERE b.agent_id='Vega' AND b.session_id='{session}'")
            self.assertEqual(re.findall(r'binding = "([^"]*)"', selected), [expected], selected)

    def test_storage_single_user(self):
        digest = "a" * 64
        receipt = "1" * 32
        task = "2" * 32
        self.execute(
            "INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
            "text,author_id,origin,rule_id,rule_version,reason) VALUES "
            "('E1','01','P17',1,'¿Cuál es el precio?','Ana','acta','R',1,'Alta')"
        )
        self.execute(
            "INSERT INTO conocimiento_evidence (artifact_id,version,event_id,digest,size) "
            f"VALUES ('F1',1,'E1','{digest}',44)"
        )
        self.execute("UPDATE conocimiento_evidence SET size=54", "Evidencia inmutable")
        self.execute("DELETE FROM conocimiento_evidence", "Evidencia inmutable")
        entry = ("INSERT INTO investigacion_delivery (receipt_id,delivery_id,agent_id,"
                 f"event_id,content,tokens) VALUES ('{receipt}','D1','Vega','E1','15',420)")
        pending = f"INSERT INTO investigacion_task (task_id,receipt_id) VALUES ('{task}','{receipt}')"
        counts = (
            "SELECT concat_ws('|', "
            "(SELECT count(*) FROM investigacion_delivery), "
            "(SELECT count(*) FROM investigacion_task), "
            "(SELECT count(*) FROM conocimiento_evidence)) AS counts"
        )
        trial = self.execute(f"BEGIN;\n{entry};\n{pending};\n{counts};\nROLLBACK;")
        self.assertIn('counts = "1|1|1"', trial)
        self.assertIn('counts = "0|0|1"', self.execute(counts))
        self.execute(f"BEGIN;\n{entry};\n{pending};\nCOMMIT;")
        self.execute(entry, "duplicate key")
        guard = "Registro de cola protegido"
        self.execute("UPDATE investigacion_delivery SET tokens=100", guard)
        self.execute("DELETE FROM investigacion_delivery", guard)
        acquire = ("UPDATE investigacion_task SET worker_id='A',lease_id='{}',"
                   "claimed_at='2030-01-01 00:00:{}+00',expires_at='2030-01-01 00:00:{}+00'")
        self.execute(acquire.format("3" * 32, "00", "10"))
        self.execute(acquire.format("4" * 32, "09", "19"), guard)
        self.execute(acquire.format("4" * 32, "10", "20"))
        self.execute(
            "INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
            "text,author_id,origin,rule_id,rule_version,reason) VALUES "
            "('E2','01','P17',2,'¿Cuál es el precio por hora?','Ana','acta','R',1,'Unidad')"
        )
        new_digest = "b" * 64
        self.execute(
            "INSERT INTO conocimiento_evidence (artifact_id,version,event_id,digest,size) "
            f"VALUES ('F1',2,'E2','{new_digest}',54)"
        )
        self.execute("UPDATE investigacion_task SET completed_at='2030-01-01 00:00:15+00',result='15'")
        self.execute("UPDATE investigacion_task SET result='otra respuesta'", guard)
        self.execute("DELETE FROM investigacion_task", guard)
        evidence = self.execute(
            "SELECT concat_ws('|',q.question_id,q.version,e.artifact_id,e.version,e.digest,e.event_id) "
            "FROM telemetria_questionevent q JOIN conocimiento_evidence e USING(event_id) ORDER BY q.version"
        )
        self.assertEqual(re.findall(r'concat_ws = "([^"]+)"', evidence),
                         [f'P17|1|F1|1|{digest}|E1', f'P17|2|F1|2|{new_digest}|E2'])
        rows = self.execute(
            "SELECT concat_ws('|',q.question_id,q.version,e.artifact_id,e.version,e.digest,"
            "d.delivery_id,d.tokens,t.result) FROM telemetria_questionevent q "
            "JOIN conocimiento_evidence e USING(event_id) JOIN investigacion_delivery d USING(event_id) "
            "JOIN investigacion_task t USING(receipt_id)"
        )
        self.assertEqual(rows.count('concat_ws = "'), 1, rows)
        self.assertIn(f'P17|1|F1|1|{digest}|D1|420|15"', rows)


def concurrent_activation(root):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from time import monotonic, sleep
    from types import SimpleNamespace
    from unittest.mock import patch
    from uuid import uuid4

    from django.db import connection
    from pruebas.history_case import configure

    configure("postgresql", root, additional_apps=[
        "servidor.conocimiento", "servidor.administracion", "servidor.agentes", "servidor.integridad"])
    from servidor.administracion import proyectos
    from servidor.administracion.models import Project, ProjectTopic, ResearchTopic
    from servidor.investigacion.acciones import timeline
    from servidor.telemetria.models import QuestionEvent

    check = unittest.TestCase()
    request = dict(user=SimpleNamespace(pk=1, is_authenticated=True, is_active=True, is_superuser=True),
                   attempt=uuid4(), question="¿Qué sendero se mide?", context="Sendero del lago",
                   topic=proyectos.NEW_TOPIC, topic_title="Senderos", topic_title_en="Trails")
    start = Barrier(2, timeout=8)
    pids = [None, None]
    begin = proyectos.begin_round

    def overlap(*args, **kwargs):
        # El ganador retiene su raíz sin confirmar hasta observar al otro
        # proceso PostgreSQL bloqueado precisamente por esta transacción.
        deadline = monotonic() + 6
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            winner, = cursor.fetchone()
            other = pids[1 - pids.index(winner)]
            while True:
                cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [other])
                if cursor.fetchone()[0]:
                    break
                if monotonic() >= deadline:
                    check.fail("No se observó el bloqueo entre las dos activaciones")
                sleep(0.02)
        return begin(*args, **kwargs)

    def activate(item):
        index, fields = item
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '12s'")
                cursor.execute("SELECT pg_backend_pid()")
                pids[index], = cursor.fetchone()
            start.wait()
            check.assertNotEqual(*pids)
            try:
                project = proyectos.activate(**fields)
            except proyectos.ActivationError as exc:
                check.assertEqual(exc.field, "activation_id")
                check.assertIn("otro contenido", str(exc))
                return None
            return project.pk, project.root_id
        finally:
            connection.close()

    with patch.object(proyectos, "begin_round", overlap), ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(activate, enumerate([request, request])))
    try:
        project = Project.objects.get()
        root = QuestionEvent.objects.get()
        check.assertEqual(results, [(project.pk, root.pk)] * 2)
        check.assertEqual((root.project_id, root.question_id, root.version), (project.pk, "P1", 1))
        topic = ResearchTopic.objects.get()
        check.assertEqual((topic.pk, topic.title, topic.title_en), ("senderos", "Senderos", "Trails"))
        link = ProjectTopic.objects.get()
        check.assertEqual((link.project_id, link.topic_id), (project.pk, topic.pk))
        opening = timeline(project.pk).get()
        check.assertEqual((opening.event_id, opening.kind), (root.pk, "round.start"))

        # Sincronizar las dos transacciones tras comprobar la ausencia del proyecto.
        record = proyectos.record_version

        def both_inserting(**fields):
            start.wait()
            return record(**fields)

        def race(drafts):
            with patch.object(proyectos, "record_version", both_inserting), ThreadPoolExecutor(2) as pool:
                return list(pool.map(activate, enumerate(drafts)))

        attempt = uuid4()
        drafts = [dict(request, attempt=attempt, question=f"¿Qué tramo del sendero {n}?") for n in (1, 2)]
        conflict = race(drafts)
        check.assertEqual(conflict.count(None), 1)
        winner = 1 - conflict.index(None)
        twins = [dict(request, attempt=uuid4(), topic_title="Lagos", topic_title_en="Lakes") for _ in range(2)]
        independent = race(twins)
        expected = [(results[0], request), (conflict[winner], drafts[winner]), *zip(independent, twins)]
        check.assertEqual(len({pid for (pid, _), _ in expected}), 4)
        check.assertEqual(len({eid for (_, eid), _ in expected}), 4)
        connection.close()
        check.assertEqual(QuestionEvent.objects.count(), 4)
        check.assertEqual(Project.objects.count(), 4)
        check.assertEqual(ResearchTopic.objects.count(), 2)
        check.assertEqual(ProjectTopic.objects.count(), 4)
        with check.assertRaisesRegex(proyectos.ActivationError, "otro contenido"):
            proyectos.activate(**drafts[1 - winner])
        for (pid, eid), fields in expected:
            current = Project.objects.get(pk=pid)
            check.assertEqual((current.root_id, current.root.project_id, current.root.text),
                              (eid, pid, fields["question"]))
            check.assertEqual((current.root.question_id, current.root.version, current.context),
                              ("P1", 1, fields["context"]))
            check.assertEqual(ProjectTopic.objects.get(project_id=pid).topic.title, fields["topic_title"])
            check.assertEqual(list(timeline(pid).values_list("sequence", "kind", "event_id")),
                              [(1, "round.start", eid)])
            check.assertEqual(proyectos.activate(**fields).root_id, eid)

        # D07. Dos conexiones intentan arrancar la misma ronda de ensayo.
        def start_trial(index):
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET statement_timeout = '12s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    pids[index], = cursor.fetchone()
                start.wait()
                check.assertNotEqual(*pids)
                return proyectos.start_trial_round(project.pk, user=request["user"])
            finally:
                connection.close()

        with ThreadPoolExecutor(2) as pool:
            check.assertEqual(list(pool.map(start_trial, range(2))), [(2, 3)] * 2)
        connection.close()
        for (pid, eid), _ in expected:
            events = [(1, "round.start", eid)]
            if pid == project.pk:
                events.extend([(2, "round.initial", eid), (3, "round.initial", eid)])
            check.assertEqual(list(timeline(pid).values_list("sequence", "kind", "event_id")), events)
            check.assertEqual(QuestionEvent.objects.get(project_id=pid).pk, eid)
    finally:
        connection.close()


def concurrent_agent_schema(root):
    """Ejecutar cada carrera en su migración. La reversión de 0008 ejecuta también RunPython."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import IntegrityError, connection
    from django.db.migrations.exceptions import IrreversibleError
    from django.db.migrations.loader import MigrationLoader
    from pruebas.history_case import configure

    configure("postgresql", root, additional_apps=[
        "servidor.conocimiento", "servidor.administracion", "servidor.agentes"])
    check = unittest.TestCase()
    loader = MigrationLoader(None)

    def migrate(name, *, reverse=False):
        target = ("agentes", name)
        migration = loader.get_migration(*target)
        step = migration.unapply if reverse else migration.apply
        with connection.schema_editor() as editor:
            step(loader.project_state(target, at_end=False), editor)

    def race(sql, first, second):
        barrier = Barrier(2, timeout=8)

        def insert(params):
            try:
                with connection.cursor() as cursor:
                    barrier.wait()
                    cursor.execute(sql, params)
                return "ok"
            except IntegrityError as error:
                cause = error.__cause__
                return cause.sqlstate, cause.diag.constraint_name
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(insert, (first, second)))

    def count(table):
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT count(*) FROM {table}")
            return cursor.fetchone()[0]

    consent = "agentes_agentreportconsent"
    prompt = "agentes_agentreportprompt"
    binding = "agentes_deliverybinding"
    last = "0008_delivery_binding"
    try:
        migrate("0006_agent_report_consent")
        check.assertNotIn(prompt, connection.introspection.table_names())
        results = race(f"INSERT INTO {consent} (agent_id,email) VALUES (repeat('a',64),%s)",
                       ("sol@example.org",), ("luz@example.org",))
        check.assertCountEqual(results, ["ok", ("23505", consent + "_agent_id_key")])
        check.assertEqual(count(consent), 1)
        migrate("0007_agent_report_prompt")
        check.assertNotIn(binding, connection.introspection.table_names())
        results = race(f"INSERT INTO {prompt} (agent_id) VALUES (%s)", ("a" * 64,), ("a" * 64,))
        check.assertEqual(results, ["ok", "ok"])
        check.assertEqual(count(prompt), 2)
        migrate(last)
        migrate(last, reverse=True)
        check.assertNotIn(binding, connection.introspection.table_names())
        check.assertEqual((count(consent), count(prompt)), (1, 2))
        migrate(last)
        check.assertEqual(count(binding), 0)
        receipt = "1" * 32
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO telemetria_questionevent (event_id,project_id,question_id,version,"
                           "text,author_id,origin,rule_id,rule_version,reason) VALUES "
                           "('E1','01','P17',1,'¿Cuál es el precio?','Ana','acta','R',1,'Alta')")
            cursor.execute("INSERT INTO investigacion_delivery "
                           "(receipt_id,delivery_id,agent_id,event_id,content,tokens) "
                           "VALUES (%s,'D0','Vega','E1','15',420)", (receipt,))
        sql = (f"INSERT INTO {binding} (delivery_id,event_id,agent_id,task_id,session_id,"
               "delivery_sha256,receipt_id,acknowledged) VALUES (%s,'E1','Vega','T1',%s,repeat('a',64),%s,%s)")
        results = race(sql, ("D1", "S1", receipt, False), ("D2", "S2", receipt, False))
        check.assertCountEqual(results, ["ok", ("23505", binding + "_receipt_id_key")])
        results = race(sql, ("D3", "S3", None, False), ("D4", "S4", None, True))
        check.assertEqual(results, ["ok", ("23514", "pending_ack_requires_receipt")])
        with check.assertRaisesRegex(IrreversibleError, "vínculos de entrega"):
            migrate(last, reverse=True)
        check.assertEqual((count(consent), count(prompt), count(binding)), (1, 2, 2))
    finally:
        connection.close()


@unittest.skipUnless(find_spec("django"), "Falta Django")
class AttemptRaceTests(unittest.TestCase):
    def exercise(self, engine):
        with tempfile.TemporaryDirectory(prefix="o7-") as folder:
            root = Path(folder)
            if engine == "postgresql":
                cluster = pg.Cluster(root)
                try:
                    pg.require("pg_ctl", "psql")
                    pg.check_socket(root)
                    cluster.prepare()
                    self.assertTrue(cluster.start())
                except pg.Unavailable as exc:
                    self.skipTest(str(exc))
            try:
                trial = subprocess.run(
                    [sys.executable, "-B", "-W", "error", "-m", "pruebas.test_storage_postgres",
                     root, "attempts", engine], cwd=pg.ROOT, text=True, capture_output=True, timeout=60,
                    env={"PATH": os.defpath, "TMPDIR": folder, "LA_HORDA_SOLO_FICTICIOS": "1"})
                self.assertEqual(trial.returncode, 0, trial.stderr)
                self.assertIn("O07 · 2 reservas · 2 acuses · 24 tokens", trial.stdout)
            finally:
                if engine == "postgresql":
                    cluster.stop()

    def test_queue_sqlite(self):
        self.exercise("sqlite3")

    @unittest.skipUnless(find_spec("psycopg"), "Falta psycopg")
    def test_queue_concurrent(self):
        self.exercise("postgresql")


def concurrent_attempts(root, engine):
    from contextlib import ExitStack
    from time import time
    from unittest.mock import patch
    from django.core.management import call_command
    from django.db import connection, transaction
    from pruebas.portal_case import _configure, check

    _configure(root, engine=engine)
    if engine == "postgresql":
        check.assertEqual(connection.vendor, "postgresql")
    check.assertFalse(connection.introspection.table_names())
    call_command("migrate", verbosity=0)
    from pruebas.panel_case import pause
    from pruebas.round_case import sample_admin
    from servidor.administracion.proyectos import activate
    from servidor.agentes import canales, catalogo, ejecucion, fundadores, intentos, mercado
    from servidor.agentes.contrato import Rejected
    from servidor.agentes.models import FounderAttempt, FounderEvent
    from servidor.investigacion.acciones import timeline
    from servidor.investigacion.queue import pending_attempts

    def race(phase):
        connection.close()
        with ExitStack() as stack:
            children = [stack.enter_context(subprocess.Popen(
                [sys.executable, "-B", "-W", "error", "-m", "pruebas.queue_case", root,
                 "attempt", engine, phase, worker], text=True, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE)) for worker in ("uno", "dos")]
            reports = []
            for index, child in enumerate(children):
                out, err = child.communicate(timeout=25)
                if phase == "interrupt":
                    check.assertEqual(child.returncode, 78 + index, err)
                    continue
                check.assertEqual(child.returncode, 0, err)
                report = json.loads(out)
                check.assertEqual(len(report), 2, (phase, index, report))
                reports.append(report)
            return reports

    def check_balance(reserved, confirmed, spent):
        balance = fundadores.summary(user=admin)
        check.assertEqual((balance["reserved_tokens"], balance["confirmed_tokens"], balance["spent_micros"]),
                          (reserved, confirmed, spent))

    def check_expired_deposit(attempt, session):
        # Simular el vencimiento dentro del depósito, sin esperar ni alterar
        # el reloj de los dos procesos que recuperarán la reserva original.
        keys = (*intentos.AMBITO, "request_id", "run_id", "reservation_id")
        response = {key: getattr(attempt, key) for key in keys}
        response["proposal"] = "Propuesta de ensayo"
        committed = []

        def expire(project, task, session, response, lease):
            transaction.on_commit(lambda: committed.append(True))
            clock.return_value = lease["expires_at"]
            return {"request_id": attempt.request_id}

        with patch.object(intentos, "time", return_value=int(time())) as clock, \
                patch.object(intentos.planificacion, "deposit", side_effect=expire) as deposit:
            with check.assertRaises(Rejected):
                intentos.depositar_respuesta(attempt.project_id, session=session,
                                             request_id=attempt.request_id, response=response)
            deposit.assert_called_once()
        check.assertEqual(committed, [])
        row = FounderAttempt.objects.get(pk=attempt.pk)
        check.assertEqual((row.state, row.response, row.receipt, row.reconciled_at),
                          ("incierto", None, None, None))
        check_balance(200, 0, 0)

    admin, now = sample_admin(), int(time())
    identities = {name: "perfil-" + name for name in catalogo.profiles()}
    rates = {model: dict(version="ensayo", input=2, output=3, cache=1) for model in catalogo.profiles().values()}
    fundadores.connect(user=admin, daily_tokens=500, included_micros=1000000, included_only=True,
                       rates=rates, identities=identities, reason="Ensayo O07", period_start=now-1, period_end=now+86400)
    check.assertFalse(fundadores.summary(user=admin)["inference_authorized"])
    projects, entries, sessions = [], [], {}
    for name in ("Atlas", "Nara"):
        project = activate(user=admin, question="¿Cuánto se espera en la sala de " + name + "?")
        projects.append(project)
        grant = ejecucion.start(project.pk, project.root_id, user=admin, estimated_minutes=6,
                                estimated_tokens=90, margin=10)
        session = mercado.Session(identities[name], name, frozenset({"planning"}), 60, 100)
        sessions[project.pk] = session
        tech = dict(model="Ensayo", model_version=None, environment_version="1", instructions_version="2", source="agent")
        canales.join_channel(project.pk, project.root_id, session=session, profile=dict(
            agent_id=session.agent_id, alias=name, technology=tech, kit_version="0.5.0"))
        fields = ("project_id", "event_id", "target_version", "task_id", "task_version", "execution_id")
        entries.append(dict(profile=name, scope={k: grant[k] for k in fields}))
    (root / "projects.json").write_text(json.dumps(entries))
    for left, right in zip(*race("start"), strict=True):
        check.assertEqual(left[0], right[0])
        check.assertCountEqual((left[1], right[1]), [True, False])
    check.assertEqual(list(FounderAttempt.objects.order_by("pk").values_list("state", flat=True)),
                      ["incierto", "enviando"])
    race("interrupt")
    check_balance(200, 0, 0)
    check.assertFalse(FounderEvent.objects.filter(kind="settle").exists())
    interrupted = {}
    for project, state in zip(projects, ("incierto", "completado"), strict=True):
        saved = FounderAttempt.objects.get(project_id=project.pk)
        interrupted[project.pk] = saved
        check.assertEqual(saved.target_version, "V1")
        check.assertEqual((saved.response is None, saved.receipt is None, saved.response_at is None),
                          (state == "incierto",) * 3)
        item, = pending_attempts(project.pk, 1)
        check.assertEqual(item, dict(request_id=saved.request_id, event_id=project.root_id, state=state,
                                    execution_id=saved.execution_id, run_id=saved.run_id))
        check.assertFalse(pending_attempts(project.pk, 2).exists())
        for kind in ("round.initial", "planning.receipt"):
            check.assertEqual(timeline(project.pk).filter(kind=kind).count(), int(state == "completado"))
    check_expired_deposit(interrupted[projects[0].pk], sessions[projects[0].pk])
    left, right = race("recover")
    check.assertEqual(left, right)
    check_balance(200, 0, 0)
    for project in projects:
        pause(project, admin, "pause")
    for results in zip(*race("settle"), strict=True):
        check.assertCountEqual(results, [True, False])
    check_balance(0, 24, 60)
    counts = dict(input_tokens=4, cache_tokens=1, output_tokens=7)
    for project, ack in zip(reversed(projects), left, strict=True):
        saved = interrupted[project.pk]
        request = dict(session=sessions[project.pk], request_id=saved.request_id)
        with patch.object(fundadores, "settle", wraps=fundadores.settle) as settle:
            check.assertIs(intentos.conciliar_intento(project.pk, **request, **counts), False)
            with check.assertRaises(ValueError):
                intentos.conciliar_intento(project.pk, **request, **dict(counts, output_tokens=8))
            settle.assert_not_called()
        attempt = FounderAttempt.objects.get(project_id=project.pk)
        check.assertEqual((attempt.pk, attempt.run_id, attempt.reservation_id),
                          (saved.pk, saved.run_id, saved.reservation_id))
        check.assertEqual(attempt.state, "completado")
        check.assertIsNotNone(ack)
        check.assertEqual(attempt.receipt, ack)
        if saved.receipt is not None:
            check.assertEqual((attempt.receipt, attempt.response_at), (saved.receipt, saved.response_at))
        check.assertEqual(attempt.usage, dict(source="adapter", state="measured", **counts))
        check.assertFalse(pending_attempts(project.pk, 1).exists())
        for kind in ("market.reserve", "round.initial", "planning.receipt"):
            check.assertEqual(timeline(project.pk).filter(kind=kind).count(), 1)
        for kind in ("start", "settle"):
            movement = FounderEvent.objects.get(kind=kind, data__run_id=attempt.run_id)
            check.assertEqual((movement.actor_id, movement.data["project_id"], movement.data["reservation_id"]),
                              (attempt.holder_id, project.pk, attempt.reservation_id))
    check.assertEqual(FounderEvent.objects.filter(kind="settle").count(), 2)
    check_balance(0, 24, 60)
    connection.close()
    print("O07 · 2 reservas · 2 acuses · 24 tokens")


if __name__ == "__main__":
    if sys.argv[2:] == ["activate-concurrent"]:
        concurrent_activation(Path(sys.argv[1]))
    elif sys.argv[2:] == ["agent-schema-concurrent"]:
        concurrent_agent_schema(Path(sys.argv[1]))
    elif sys.argv[2:3] == ["attempts"]:
        concurrent_attempts(Path(sys.argv[1]), sys.argv[3])
    else:
        schema(Path(sys.argv[1]), *sys.argv[2:])
