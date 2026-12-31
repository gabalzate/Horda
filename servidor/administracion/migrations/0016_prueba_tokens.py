from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('administracion', '0015_solicitud_nan')]
    operations = [
        migrations.AddField(model_name='weblaunchrequest', name='token_test',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='weblaunchrequest', name='observed_period_start',
                            field=models.BigIntegerField(null=True)),
        migrations.AddField(model_name='weblaunchrequest', name='observed_period_end',
                            field=models.BigIntegerField(null=True)),
    ]
