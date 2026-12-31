from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('administracion', '0012_rateconfirmation'),
    ]
    operations = [migrations.CreateModel(name='FounderModelLimits', fields=[
        ('owner', models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                       related_name='+', primary_key=True, serialize=False)),
        ('limits', models.JSONField()),
    ])]
