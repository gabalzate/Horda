from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('administracion', '0013_limites_modelos')]
    operations = [migrations.CreateModel(name='ModelRateConfirmation', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('model_id', models.CharField(max_length=128)), ('version', models.CharField(max_length=128)),
        ('amounts', models.JSONField()),
        ('operator', models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')),
        ('period_start', models.BigIntegerField()), ('period_end', models.BigIntegerField()),
        ('checked_at', models.BigIntegerField()), ('limite', models.BigIntegerField()),
    ], options={'unique_together': {('model_id', 'version')}})]
