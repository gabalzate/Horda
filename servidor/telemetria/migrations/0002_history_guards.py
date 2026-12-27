"""Protección también ante escrituras directas y cambios masivos."""

from django.db import migrations


INVALID = """
    trim(NEW.event_id) = '' OR trim(NEW.project_id) = ''
    OR trim(NEW.question_id) = '' OR trim(NEW.text) = ''
    OR trim(NEW.author_id) = '' OR trim(NEW.origin) = ''
    OR trim(NEW.rule_id) = '' OR trim(NEW.reason) = ''
    OR trim(NEW.run_id) = ''
    OR (NEW.version > 1 AND NOT EXISTS (
        SELECT 1 FROM telemetria_questionevent
        WHERE project_id = NEW.project_id AND question_id = NEW.question_id
          AND version = NEW.version - 1
    ))
"""


def install(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(f"""
            CREATE FUNCTION guard_question_history() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP <> 'INSERT' THEN
                    RAISE EXCEPTION 'Historial inmutable' USING ERRCODE = '23514';
                END IF;
                IF {INVALID} THEN
                    RAISE EXCEPTION 'Versión incompleta' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END;
            $$
        """)
        editor.execute("""
            CREATE TRIGGER question_history BEFORE INSERT OR UPDATE OR DELETE
            ON telemetria_questionevent FOR EACH ROW
            EXECUTE FUNCTION guard_question_history()
        """)
    elif editor.connection.vendor == "sqlite":
        for action in ("INSERT", "UPDATE", "DELETE"):
            condition = f"WHEN {INVALID}" if action == "INSERT" else ""
            editor.execute(f"""
                CREATE TRIGGER question_history_{action} BEFORE {action}
                ON telemetria_questionevent FOR EACH ROW {condition}
                BEGIN SELECT RAISE(ABORT, 'Historial inválido'); END
            """)
    else:
        raise NotImplementedError(editor.connection.vendor)


def uninstall(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("DROP TRIGGER question_history ON telemetria_questionevent")
        editor.execute("DROP FUNCTION guard_question_history()")
    else:
        for action in ("INSERT", "UPDATE", "DELETE"):
            editor.execute(f"DROP TRIGGER question_history_{action}")


class Migration(migrations.Migration):
    dependencies = [("telemetria", "0001_initial")]
    operations = [migrations.RunPython(install, uninstall)]
