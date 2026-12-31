from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('agentes', '0011_turn_policies')]
    operations = [migrations.AddField(
        model_name='sessionbudget', name='critique_retry_attempt', field=models.PositiveBigIntegerField(null=True),
    )]
