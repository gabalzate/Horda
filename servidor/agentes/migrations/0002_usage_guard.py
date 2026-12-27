from django.db import migrations

from servidor.migration_guards import append_only_v1, remove_guard_v1


TABLE = "agentes_usagereport"


def install(apps, editor):
    valid = """
        trim(NEW.run_id) <> '' AND trim(NEW.agent_id) <> ''
        AND EXISTS (SELECT 1 FROM investigacion_researchevent e
                     WHERE e.uid = NEW.reservation_id AND e.kind = 'market.reserve'
                       AND e.actor_id = NEW.agent_id)
        AND (NEW.revision = 1 OR EXISTS (
            SELECT 1 FROM agentes_usagereport r
             WHERE r.agent_id = NEW.agent_id AND r.run_id = NEW.run_id
               AND r.revision = NEW.revision - 1 AND r.reservation_id = NEW.reservation_id
               AND (NOT r.final OR NEW.final)
               AND (r.state <> 'measured' OR NEW.state = 'measured')
               AND (r.state <> 'estimated' OR NEW.state <> 'unknown')
               AND (NEW.corrected OR (NOT r.final AND
                    (r.state <> 'measured' OR r.tokens <= NEW.tokens)))
        ))
    """
    sqlite = valid + """
        AND typeof(NEW.revision) = 'integer' AND NEW.revision BETWEEN 1 AND 2147483647
        AND length(NEW.run_id) BETWEEN 1 AND 128
        AND (NEW.tokens IS NULL OR typeof(NEW.tokens) = 'integer')
        AND NEW.final IN (0, 1) AND NEW.corrected IN (0, 1)
    """
    append_only_v1(editor, table=TABLE, stamp="received_at",
                   unique=[("id",), ("agent_id", "run_id", "revision")],
                   valid_sqlite=sqlite, valid_postgres=valid)


def uninstall(apps, editor):
    remove_guard_v1(editor, TABLE)


class Migration(migrations.Migration):
    dependencies = [("agentes", "0001_initial")]
    operations = [migrations.RunPython(install, uninstall)]
