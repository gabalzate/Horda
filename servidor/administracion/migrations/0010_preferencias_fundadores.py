from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("administracion", "0009_source_report_consent"),
    ]

    operations = [
        migrations.CreateModel(
            name="FounderPlan",
            fields=[
                ("owner", models.OneToOneField(to=settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                               primary_key=True, related_name="+", serialize=False)),
                ("plan", models.JSONField()),
            ],
        ),
    ]
