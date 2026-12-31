from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('agentes', '0009_founder_attempt')]
    operations = [migrations.CreateModel(name='SessionBudget', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('execution', models.CharField(max_length=32, unique=True)),
        ('project_id', models.CharField(db_index=True, max_length=128)),
        ('owner_id', models.PositiveBigIntegerField()),
        ('revision', models.PositiveBigIntegerField(default=1)),
        ('movements', models.JSONField()), ('agents', models.JSONField()),
    ])]
