"""Consentimiento voluntario. Las autorías existentes siguen sin suscripción."""

from django.db import migrations, models
from django.db.models.functions import Now


class Migration(migrations.Migration):
    dependencies = [("administracion", "0008_source_document")]

    operations = [
        migrations.CreateModel(
            name="SourceReportConsent",
            fields=[
                ("author", models.OneToOneField(primary_key=True, related_name="+", serialize=False,
                                                on_delete=models.PROTECT, to="administracion.sourceauthor")),
                ("email", models.EmailField(max_length=254)),
                ("requested_at", models.DateTimeField(db_default=Now(), editable=False)),
            ],
        ),
    ]
