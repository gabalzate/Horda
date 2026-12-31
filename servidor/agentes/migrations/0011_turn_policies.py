from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('agentes', '0010_session_budget')]
    operations = [migrations.AddField(
        model_name='sessionbudget', name='turn_policies', field=models.JSONField(default=list),
    )]
