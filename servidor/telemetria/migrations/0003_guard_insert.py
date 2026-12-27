"""Valida también las escrituras directas de una versión de pregunta."""

from django.db import migrations


FIELDS = ("event_id", "project_id", "question_id", "text", "author_id", "origin",
          "rule_id", "reason", "run_id")
# Caracteres de espacio reconocidos por str.strip() en la aplicación.
SPACES = (*range(9, 14), *range(28, 33), 133, 160, 5760, *range(8192, 8203),
          8232, 8233, 8239, 8287, 12288)


def install(apps, editor):
    vendor = editor.connection.vendor
    if vendor == "postgresql":
        whitespace = " || ".join(f"chr({code})" for code in SPACES)
        invalid = " OR ".join(f"btrim(NEW.{field}, spaces) = ''" for field in FIELDS)
        editor.execute(f"""
            CREATE FUNCTION validate_question_insert() RETURNS trigger
            LANGUAGE plpgsql AS $$
            DECLARE spaces text := {whitespace};
            BEGIN
                IF {invalid} THEN
                    RAISE EXCEPTION 'Campo vacío' USING ERRCODE = '23514';
                END IF;
                IF NEW.recorded_at IS DISTINCT FROM statement_timestamp() THEN
                    RAISE EXCEPTION 'Fecha de registro inválida' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END;
            $$
        """)
        editor.execute("""
            CREATE TRIGGER validate_question_insert BEFORE INSERT
            ON telemetria_questionevent FOR EACH ROW
            EXECUTE FUNCTION validate_question_insert()
        """)
    elif vendor == "sqlite":
        whitespace = "char(" + ",".join(map(str, SPACES)) + ")"
        invalid = " OR ".join(f"trim(NEW.{field}, {whitespace}) = ''" for field in FIELDS)
        editor.execute(f"""
            CREATE TRIGGER validate_question_insert BEFORE INSERT ON telemetria_questionevent
            FOR EACH ROW WHEN {invalid}
                OR NEW.recorded_at IS NOT strftime('%Y-%m-%d %H:%M:%f', 'now')
                OR EXISTS (SELECT 1 FROM telemetria_questionevent
                           WHERE event_id = NEW.event_id OR rowid = NEW.rowid
                              OR (project_id = NEW.project_id AND question_id = NEW.question_id
                                  AND version = NEW.version))
            BEGIN SELECT RAISE(ABORT, 'Inserción de historial inválida'); END
        """, params=None)
    else:
        raise NotImplementedError(vendor)


def uninstall(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("DROP TRIGGER validate_question_insert ON telemetria_questionevent")
        editor.execute("DROP FUNCTION validate_question_insert()")
    else:
        editor.execute("DROP TRIGGER validate_question_insert")


class Migration(migrations.Migration):
    dependencies = [("telemetria", "0002_history_guards")]
    operations = [migrations.RunPython(install, uninstall)]
