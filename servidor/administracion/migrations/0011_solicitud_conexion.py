from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("administracion", "0010_preferencias_fundadores"),
    ]

    operations = [
        migrations.CreateModel(
            name="ConnectionRequest",
            fields=[
                ("owner", models.OneToOneField(to=settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                               primary_key=True, related_name="+", serialize=False)),
                ("project", models.ForeignKey(to="administracion.project", on_delete=models.CASCADE, related_name="+")),
                ("requested_at", models.DateTimeField(auto_now=True)),
            ],
        ),
    ]
