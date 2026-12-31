from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('administracion', '0014_tarifas_catalogo'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [migrations.CreateModel(name='WebLaunchRequest', fields=[
        ('owner', models.OneToOneField(to=settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True, serialize=False, related_name='+')),
        ('project', models.ForeignKey(to='administracion.project', on_delete=models.CASCADE, related_name='+')),
        ('requested_at', models.DateTimeField(auto_now=True)),
        ('individual', models.JSONField()),
        ('state', models.CharField(max_length=16, default='pending')),
        ('models', models.JSONField()),
    ])]
