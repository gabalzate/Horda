"""Sin versión acreditada en 0005 no se infiere una de la lista actual."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("telemetria", "0005_trialstart")]

    operations = [
        migrations.AddField(
            model_name="trialstart", name="initial_version",
            field=models.CharField(max_length=128, null=True),
        ),
        migrations.AddField(
            model_name="trialstart", name="expired",
            field=models.BooleanField(default=False),
        ),
    ]
