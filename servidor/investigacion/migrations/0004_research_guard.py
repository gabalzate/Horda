from django.db import migrations

from servidor.migration_guards import append_only_v1, remove_guard_v1


TABLE = "investigacion_researchevent"


def install(apps, editor):
    valid = """
        EXISTS (SELECT 1 FROM telemetria_questionevent
            WHERE event_id = NEW.event_id AND project_id = NEW.project_id)
        AND trim(NEW.actor_id) <> '' AND trim(NEW.kind) <> ''
        AND trim(NEW.rule_id) <> '' AND trim(NEW.reason) <> ''
        AND (NEW.sequence = 1 OR EXISTS (
            SELECT 1 FROM investigacion_researchevent
            WHERE project_id = NEW.project_id AND sequence = NEW.sequence - 1
        ))
    """
    append_only_v1(editor, table=TABLE, stamp="occurred_at",
                   unique=[("uid",), ("project_id", "sequence")],
                   valid_sqlite=valid, valid_postgres=valid)


def uninstall(apps, editor):
    remove_guard_v1(editor, TABLE)


class Migration(migrations.Migration):
    dependencies = [("investigacion", "0003_research_events")]
    operations = [migrations.RunPython(install, uninstall)]
