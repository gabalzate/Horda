from django.db import migrations, models
from django.db.models.functions import Now


def protect_attempts(apps, schema_editor):
    from django.db.migrations.exceptions import IrreversibleError

    attempt = apps.get_model("agentes", "FounderAttempt")
    db = schema_editor.connection
    if db.vendor == "postgresql":
        table = schema_editor.quote_name(attempt._meta.db_table)
        schema_editor.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
    if attempt.objects.using(db.alias).exists():
        raise IrreversibleError("Hay intentos y reservas que 0008 no puede conservar")


class Migration(migrations.Migration):
    dependencies = [
        ('agentes', '0008_delivery_binding'),
    ]

    operations = [
        migrations.CreateModel(
            name='FounderAttempt',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('project_id', models.CharField(editable=False, max_length=128)),
                ('event_id', models.CharField(editable=False, max_length=128)),
                ('target_version', models.CharField(editable=False, max_length=128)),
                ('task_id', models.CharField(editable=False, max_length=128)),
                ('task_version', models.CharField(editable=False, max_length=128)),
                ('request_id', models.CharField(editable=False, max_length=128, unique=True)),
                ('holder_id', models.CharField(editable=False, max_length=128)),
                ('run_id', models.CharField(editable=False, max_length=128, unique=True)),
                ('reservation_id', models.CharField(editable=False, max_length=128, unique=True)),
                ('session_id', models.CharField(editable=False, max_length=128)),
                ('execution_id', models.CharField(editable=False, max_length=32)),
                ('permission_sequence', models.PositiveBigIntegerField(editable=False)),
                ('state', models.CharField(default='reservado', editable=False, max_length=16)),
                ('response', models.JSONField(blank=True, editable=False, null=True)),
                ('receipt', models.JSONField(blank=True, editable=False, null=True)),
                ('usage', models.JSONField(blank=True, editable=False, null=True)),
                ('response_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('reconciled_at', models.DateTimeField(blank=True, editable=False, null=True)),
                ('created_at', models.DateTimeField(db_default=Now(), editable=False)),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(
                        fields=('project_id', 'event_id', 'target_version', 'task_id', 'task_version', 'holder_id'),
                        name='unique_founder_attempt_target',
                    ),
                    models.CheckConstraint(
                        condition=models.Q(state__in=['reservado', 'enviando', 'completado', 'incierto']),
                        name='valid_founder_attempt_state',
                    ),
                ],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, protect_attempts),
    ]
