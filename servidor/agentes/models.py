"""Participación voluntaria. El fondo fundador se registra aparte."""
from django.db import models
from django.db.models.functions import Now


class AgentReportConsent(models.Model):
    """Solo solicitudes vigentes. La clave acredita al agente, nunca a la persona."""
    agent_id = models.CharField(max_length=64, unique=True, editable=False)
    email = models.EmailField()
    requested_at = models.DateTimeField(db_default=Now(), editable=False)


class AgentReportPrompt(models.Model):
    """Consulta de alta en curso. Una baja invalida las consultas de la misma clave."""
    agent_id = models.CharField(max_length=64, db_index=True, editable=False)


class DeliveryBinding(models.Model):
    """Referencia privada de O09. El evento identifica proyecto, pregunta y versión."""
    delivery_id = models.CharField(max_length=128, primary_key=True, editable=False)
    event = models.ForeignKey("telemetria.QuestionEvent", on_delete=models.PROTECT, related_name="+")
    agent_id = models.CharField(max_length=128, editable=False)
    task_id = models.CharField(max_length=128, editable=False)
    session_id = models.CharField(max_length=128, editable=False, db_index=True)
    delivery_sha256 = models.CharField(max_length=64, editable=False)
    receipt = models.OneToOneField("investigacion.Delivery", null=True, on_delete=models.PROTECT, related_name="+")
    acknowledged = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(acknowledged=False) | models.Q(receipt__isnull=False),
                                   name="pending_ack_requires_receipt"),
        ]


class UsageReport(models.Model):
    """Cada revisión conserva el acumulado original y su origen, incluso tras una corrección."""
    reservation = models.ForeignKey("investigacion.ResearchEvent", on_delete=models.PROTECT)
    agent_id = models.CharField(max_length=128)
    run_id = models.CharField(max_length=128)
    revision = models.PositiveIntegerField()
    state = models.CharField(max_length=12)
    tokens = models.PositiveBigIntegerField(null=True)
    source = models.CharField(max_length=24, null=True)
    final = models.BooleanField()
    corrected = models.BooleanField()
    received_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["agent_id", "run_id", "revision"], name="usage_per_revision"),
            models.CheckConstraint(
                condition=models.Q(revision__gte=1) & (
                    models.Q(state="unknown", source__isnull=True, tokens__isnull=True)
                    | models.Q(state__in=["estimated", "measured"], source__isnull=False,
                               source__in=["agent", "kit", "adapter", "environment"], tokens__isnull=False)
                ),
                name="valid_usage_observation",
            ),
        ]


class FounderFund(models.Model):
    """La fila única serializa las autorizaciones de todos los proyectos."""
    id = models.PositiveSmallIntegerField(primary_key=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name="one_founder_fund")]


class FounderEvent(models.Model):
    """Las sesiones y los importes del ensayo se reconstruyen del historial común."""
    sequence = models.PositiveBigIntegerField(unique=True)
    kind = models.CharField(max_length=64)
    actor_id = models.CharField(max_length=128)
    reason = models.TextField()
    data = models.JSONField()
    occurred_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(sequence__gte=1), name="positive_founder_sequence"),
        ]

    @classmethod
    def owns_identity(cls, agent_id):
        """Las cinco claves configuradas pertenecen al fondo en todos los proyectos."""
        record = cls.objects.filter(kind="connect").order_by("sequence").last()
        return record is not None and agent_id in record.data["identities"].values()


class SessionBudget(models.Model):
    execution = models.CharField(max_length=32, unique=True)
    project_id = models.CharField(max_length=128, db_index=True)
    owner_id = models.PositiveBigIntegerField()
    revision = models.PositiveBigIntegerField(default=1)
    movements = models.JSONField()
    agents = models.JSONField()
    turn_policies = models.JSONField(default=list)
    critique_retry_attempt = models.PositiveBigIntegerField(null=True)


class FounderAttempt(models.Model):
    '''Intento persistido antes de inferir. La reserva sobrevive a la duda.'''
    project_id = models.CharField(max_length=128, editable=False)
    event_id = models.CharField(max_length=128, editable=False)
    target_version = models.CharField(max_length=128, editable=False)
    task_id = models.CharField(max_length=128, editable=False)
    task_version = models.CharField(max_length=128, editable=False)
    request_id = models.CharField(max_length=128, unique=True, editable=False)
    holder_id = models.CharField(max_length=128, editable=False)
    run_id = models.CharField(max_length=128, unique=True, editable=False)
    reservation_id = models.CharField(max_length=128, unique=True, editable=False)
    session_id = models.CharField(max_length=128, editable=False)
    execution_id = models.CharField(max_length=32, editable=False)
    permission_sequence = models.PositiveBigIntegerField(editable=False)
    state = models.CharField(max_length=16, default='reservado', editable=False)
    response = models.JSONField(null=True, blank=True, editable=False)
    receipt = models.JSONField(null=True, blank=True, editable=False)
    usage = models.JSONField(null=True, blank=True, editable=False)
    response_at = models.DateTimeField(null=True, blank=True, editable=False)
    reconciled_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['project_id', 'event_id', 'target_version', 'task_id', 'task_version', 'holder_id'],
                name='unique_founder_attempt_target',
            ),
            models.CheckConstraint(
                condition=models.Q(state__in=['reservado', 'enviando', 'completado', 'incierto']),
                name='valid_founder_attempt_state',
            ),
        ]
