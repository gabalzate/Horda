"""El informe mensual se solicita por separado. No inferir permisos de sesiones anteriores."""
from django.db import migrations, models
from django.db.models.functions import Now


class Migration(migrations.Migration):
    dependencies = [("agentes", "0005_founder_usage")]

    operations = [
        migrations.CreateModel(
            name="AgentReportConsent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("agent_id", models.CharField(editable=False, max_length=64, unique=True)),
                ("email", models.EmailField(max_length=254)),
                ("requested_at", models.DateTimeField(db_default=Now(), editable=False)),
            ],
        ),
    ]
