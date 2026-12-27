"""Conservar el motivo, la raíz y los parámetros iniciales de cada proyecto."""

from django.db import migrations

from servidor.migration_guards import append_only_v1, remove_guard_v1


TABLE = "administracion_project"
ROOT = """
    EXISTS (SELECT 1 FROM telemetria_questionevent q
            WHERE q.event_id = NEW.root_id AND q.project_id = NEW.project_id
            AND q.version = 1 AND q.question_id = 'P1')
"""


def install(apps, editor):
    append_only_v1(editor, table=TABLE, stamp="activated_at",
                   unique=[("project_id",), ("root_id",)],
                   valid_postgres=ROOT, valid_sqlite=ROOT)


def uninstall(apps, editor):
    remove_guard_v1(editor, TABLE)


class Migration(migrations.Migration):
    dependencies = [("administracion", "0001_initial")]
    operations = [migrations.RunPython(install, uninstall)]
