from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('administracion', '0016_prueba_tokens')]
    operations = [
        migrations.AddField('weblaunchrequest', 'session_budget', models.BooleanField(default=False)),
        migrations.AddField('weblaunchrequest', 'error_code', models.CharField(max_length=64, default='', blank=True)),
    ]
