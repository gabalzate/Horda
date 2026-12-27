"""Agrupación del directorio sin alterar los registros de activación de T010."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("administracion", "0006_source_review_note")]
    operations = [
        migrations.CreateModel(
            name="ResearchTopic",
            fields=[
                ("code", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("title", models.CharField(max_length=160)),
                ("title_en", models.CharField(blank=True, max_length=160)),
            ],
        ),
        migrations.CreateModel(
            name="ProjectTopic",
            fields=[
                ("project", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, primary_key=True,
                                                  related_name="classification", serialize=False,
                                                  to="administracion.project")),
                ("topic", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                            to="administracion.researchtopic")),
            ],
        ),
    ]
