from django.db import migrations

from servidor.migration_guards import append_only_v1, remove_guard_v1


TABLE = "agentes_founderevent"


def install(apps, editor):
    valid = """
        trim(NEW.actor_id) <> '' AND trim(NEW.kind) <> '' AND trim(NEW.reason) <> ''
        AND EXISTS (SELECT 1 FROM agentes_founderfund WHERE id = 1)
        AND (NEW.sequence = 1 OR EXISTS (
            SELECT 1 FROM agentes_founderevent WHERE sequence = NEW.sequence - 1
        ))
    """
    append_only_v1(editor, table=TABLE, stamp="occurred_at", unique=[("id",), ("sequence",)],
                   valid_sqlite=valid + " AND typeof(NEW.sequence)='integer'", valid_postgres=valid)


def uninstall(apps, editor):
    remove_guard_v1(editor, TABLE)


class Migration(migrations.Migration):
    dependencies = [("agentes", "0003_founder_fund")]
    operations = [
        migrations.RunSQL("INSERT INTO agentes_founderfund (id) VALUES (1)",
                          "DELETE FROM agentes_founderfund WHERE id = 1"),
        migrations.RunPython(install, uninstall),
    ]
