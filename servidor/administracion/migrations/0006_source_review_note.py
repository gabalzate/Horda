import django.db.models.deletion
from django.db import migrations, models
from django.db.models.functions import Now

from servidor.migration_guards import append_only_v1, remove_guard_v1


NOTE = "administracion_sourcereviewnote"


def install(apps, editor):
    valid = "trim(NEW.private_reason) <> ''"
    append_only_v1(editor, table=NOTE, stamp="registered_at", unique=[("review_id",)],
                   valid_sqlite=valid, valid_postgres=valid)


def uninstall(apps, editor):
    remove_guard_v1(editor, NOTE)


class Migration(migrations.Migration):
    dependencies = [("administracion", "0005_source_clarifications")]
    operations = [
        migrations.CreateModel(
            name="SourceReviewNote",
            fields=[
                ("review", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, primary_key=True,
                                                related_name="+", serialize=False, to="administracion.sourcereview")),
                ("private_reason", models.TextField()),
                ("registered_at", models.DateTimeField(db_default=Now(), editable=False)),
            ],
        ),
        migrations.RunPython(install, uninstall),
    ]
