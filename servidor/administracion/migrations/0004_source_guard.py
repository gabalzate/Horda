from django.db import migrations

from servidor.migration_guards import append_only_v1, remove_guard_v1


SOURCE = "administracion_publicsource"
REVIEW = "administracion_sourcereview"


def install(apps, editor):
    valid = """NEW.revision = 1 OR EXISTS (
        SELECT 1 FROM administracion_sourcereview
        WHERE source_id = NEW.source_id AND revision = NEW.revision - 1
    )"""
    append_only_v1(editor, table=SOURCE, stamp="received_at", unique=[("contribution_id",)])
    append_only_v1(editor, table=REVIEW, stamp="registered_at",
                   unique=[("id",), ("source_id", "revision")],
                   valid_sqlite=valid, valid_postgres=valid)


def uninstall(apps, editor):
    remove_guard_v1(editor, REVIEW)
    remove_guard_v1(editor, SOURCE)


class Migration(migrations.Migration):
    dependencies = [("administracion", "0003_sources")]
    operations = [migrations.RunPython(install, uninstall)]
