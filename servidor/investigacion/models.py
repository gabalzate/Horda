"""Una entrega genera una sola tarea de cálculo en segundo plano."""

from uuid import uuid4

from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Now


class Delivery(models.Model):
    receipt_id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    # Alcance global provisional de delivery_id para el ensayo O09/O10.
    delivery_id = models.CharField(max_length=128, unique=True)
    agent_id = models.CharField(max_length=128)
    event = models.ForeignKey("telemetria.QuestionEvent", on_delete=models.PROTECT)
    content = models.TextField()
    tokens = models.PositiveBigIntegerField(null=True)
    received_at = models.DateTimeField(db_default=Now(), editable=False)

    @property
    def task_id(self):
        return self.task.pk


class Task(models.Model):
    task_id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    receipt = models.OneToOneField(Delivery, on_delete=models.PROTECT)
    worker_id = models.CharField(max_length=128, null=True)
    lease_id = models.UUIDField(null=True)
    claimed_at = models.DateTimeField(null=True)
    expires_at = models.DateTimeField(null=True)
    # El resultado pertenece a la tarea. Reintentar no agrega otro registro.
    result = models.TextField(null=True)
    completed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                name="task_lease_complete",
                condition=(
                    Q(worker_id__isnull=True, lease_id__isnull=True, claimed_at__isnull=True,
                      expires_at__isnull=True, result__isnull=True)
                    | Q(worker_id__isnull=False, lease_id__isnull=False, claimed_at__isnull=False,
                        expires_at__isnull=False, expires_at__gt=F("claimed_at"))
                ),
            ),
            models.CheckConstraint(
                name="task_result_in_lease",
                condition=(
                    Q(result__isnull=True, completed_at__isnull=True)
                    | Q(result__isnull=False, completed_at__isnull=False,
                        completed_at__gte=F("claimed_at"), completed_at__lt=F("expires_at"))
                ),
            ),
        ]


class ResearchEvent(models.Model):
    """Acción sobre una versión concreta de una pregunta, ordenada por proyecto."""

    uid = models.UUIDField(primary_key=True, editable=False, default=uuid4)
    project_id = models.CharField(max_length=128)
    sequence = models.PositiveBigIntegerField()
    event = models.ForeignKey("telemetria.QuestionEvent", on_delete=models.PROTECT)
    kind = models.CharField(max_length=64)
    actor_id = models.CharField(max_length=128)
    rule_id = models.CharField(max_length=128)
    rule_version = models.PositiveIntegerField()
    reason = models.TextField()
    data = models.JSONField()
    occurred_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project_id", "sequence"], name="research_event_sequence"),
            models.CheckConstraint(condition=Q(sequence__gte=1, rule_version__gte=1),
                                   name="positive_research_versions"),
        ]
