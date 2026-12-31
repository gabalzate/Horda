from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('administracion', '0011_solicitud_conexion'),
    ]
    operations = [migrations.CreateModel(name='RateConfirmation', fields=[
        ('version', models.CharField(max_length=128, primary_key=True, serialize=False)),
        ('operator', models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')),
        ('period_start', models.BigIntegerField()), ('period_end', models.BigIntegerField()),
        ('checked_at', models.BigIntegerField()),
    ])]
