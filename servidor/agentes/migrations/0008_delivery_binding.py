"""Vínculos privados de O09. Las entregas anteriores carecen de un anuncio acreditado."""

import django.db.models.deletion
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def protect_bindings(apps, schema_editor):
    """0007 no puede representar ni los anuncios ni los acuses de 0008."""
    binding = apps.get_model("agentes", "DeliveryBinding")
    connection = schema_editor.connection
    if connection.vendor == "postgresql":
        # Impedir una escritura entre la comprobación y la retirada de la tabla.
        table = schema_editor.quote_name(binding._meta.db_table)
        schema_editor.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
    if binding.objects.using(connection.alias).exists():
        raise IrreversibleError(
            "Hay vínculos de entrega en 0008. La reversión a 0007 perdería sus titulares y acuses."
        )


class Migration(migrations.Migration):

    dependencies = [
        ('agentes', '0007_agent_report_prompt'),
        ('investigacion', '0004_research_guard'),
        ('telemetria', '0006_trialstart_scope'),
    ]

    operations = [
        migrations.CreateModel(
            name='DeliveryBinding',
            fields=[
                ('delivery_id', models.CharField(editable=False, max_length=128, primary_key=True, serialize=False)),
                ('agent_id', models.CharField(editable=False, max_length=128)),
                ('task_id', models.CharField(editable=False, max_length=128)),
                ('session_id', models.CharField(db_index=True, editable=False, max_length=128)),
                ('delivery_sha256', models.CharField(editable=False, max_length=64)),
                ('acknowledged', models.BooleanField(default=False)),
                ('event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='telemetria.questionevent')),
                ('receipt', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='investigacion.delivery')),
            ],
            options={
                'constraints': [models.CheckConstraint(condition=models.Q(('acknowledged', False), ('receipt__isnull', False), _connector='OR'), name='pending_ack_requires_receipt')],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, protect_bindings),
    ]
