"""Metadatos opcionales del original, sin inferirlos de las referencias anteriores."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("administracion", "0007_research_topics")]

    # Columnas anulables sin valor por defecto. SQLite conserva la tabla
    # y sus protecciones de solo inserción durante la ampliación.
    operations = [
        migrations.AddField(
            model_name="publicsource", name="document_title",
            field=models.CharField(max_length=240, blank=True, null=True),
        ),
        migrations.AddField(
            model_name="publicsource", name="issuer",
            field=models.CharField(max_length=240, blank=True, null=True),
        ),
    ]
