"""Coordinar respuestas de alta pendientes entre anfitriones sin copiar el contacto."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("agentes", "0006_agent_report_consent")]

    operations = [
        migrations.CreateModel(
            name="AgentReportPrompt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("agent_id", models.CharField(db_index=True, editable=False, max_length=64)),
            ],
        ),
    ]
