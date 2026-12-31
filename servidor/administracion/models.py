"""La activación fija la pregunta original y los parámetros aplicados."""

from django.conf import settings
from django.db import models
from django.db.models.functions import Now


class FounderModelLimits(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True,
                                 related_name="+")
    limits = models.JSONField()


class FounderPlan(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True,
                                 related_name="+")
    plan = models.JSONField()


class Project(models.Model):
    project_id = models.CharField(max_length=32, primary_key=True)
    root = models.OneToOneField("telemetria.QuestionEvent", on_delete=models.PROTECT)
    settings_snapshot = models.JSONField()
    context = models.TextField(blank=True)
    activated_at = models.DateTimeField(db_default=Now(), editable=False)


class ConnectionRequest(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True,
                                 related_name="+")
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="+")
    requested_at = models.DateTimeField(auto_now=True)


class WebLaunchRequest(models.Model):
    observed_period_start = models.BigIntegerField(null=True)
    observed_period_end = models.BigIntegerField(null=True)
    token_test = models.BooleanField(default=False)
    session_budget = models.BooleanField(default=False)
    error_code = models.CharField(max_length=64, default='', blank=True)
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, primary_key=True, on_delete=models.CASCADE, related_name='+')
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='+')
    requested_at = models.DateTimeField(auto_now=True)
    individual = models.JSONField()
    state = models.CharField(max_length=16, default='pending')
    models = models.JSONField()


class ResearchTopic(models.Model):
    """Categoría del directorio público. El código de filtro es independiente del idioma."""

    code = models.CharField(primary_key=True, max_length=64)
    title = models.CharField(max_length=160)
    title_en = models.CharField(max_length=160, blank=True)


class ProjectTopic(models.Model):
    """La clasificación es opcional y no modifica la activación ni el historial del árbol."""

    project = models.OneToOneField(Project, primary_key=True, on_delete=models.PROTECT, related_name="classification")
    topic = models.ForeignKey(ResearchTopic, on_delete=models.PROTECT)


class PublicSource(models.Model):
    """Fuente recibida sin cuenta, enlazada a la versión de pregunta consultada."""

    contribution_id = models.UUIDField(primary_key=True, editable=False)
    event = models.ForeignKey("telemetria.QuestionEvent", on_delete=models.PROTECT)
    citation = models.TextField()
    document_title = models.CharField(max_length=240, blank=True, null=True)
    issuer = models.CharField(max_length=240, blank=True, null=True)
    passage = models.TextField(blank=True)
    public_credit = models.CharField(max_length=80, blank=True)
    received_at = models.DateTimeField(db_default=Now(), editable=False)


class SourceReview(models.Model):
    """Seguimiento editorial. reason es el mensaje público, también en el historial anterior."""

    source = models.ForeignKey(PublicSource, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    reviewer_id = models.CharField(max_length=128)
    status = models.CharField(max_length=32)
    reason = models.TextField()
    registered_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("source", "revision"), name="unique_source_review"),
        ]


class SourceReviewNote(models.Model):
    """Justificación privada de una excepción. Sin acceso inverso desde la ficha pública."""

    review = models.OneToOneField(SourceReview, primary_key=True, on_delete=models.PROTECT, related_name="+")
    private_reason = models.TextField()
    registered_at = models.DateTimeField(db_default=Now(), editable=False)


class SourceAuthor(models.Model):
    """Vínculo privado con la sesión creadora. El enlace de lectura no lo contiene."""

    source = models.OneToOneField(PublicSource, primary_key=True, on_delete=models.PROTECT)
    digest = models.CharField(max_length=64, editable=False)
    registered_at = models.DateTimeField(db_default=Now(), editable=False)


class SourceReportConsent(models.Model):
    """Solicitud privada del informe de un aporte. Se elimina al retirar el permiso."""

    author = models.OneToOneField(SourceAuthor, primary_key=True, related_name="+", on_delete=models.PROTECT)
    email = models.EmailField()
    requested_at = models.DateTimeField(db_default=Now(), editable=False)


class SourceClarification(models.Model):
    """Contestación única a una petición editorial. Las científicas siguen en el expediente de ayuda."""

    review = models.OneToOneField(SourceReview, primary_key=True, on_delete=models.PROTECT,
                                  related_name="clarification")
    text = models.TextField()
    received_at = models.DateTimeField(db_default=Now(), editable=False)


class RateConfirmation(models.Model):
    """Solo la fecha del contraste privado: no contiene saldo ni credenciales."""
    version = models.CharField(max_length=128, primary_key=True)
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    period_start = models.BigIntegerField()
    period_end = models.BigIntegerField()
    checked_at = models.BigIntegerField()


class ModelRateConfirmation(models.Model):
    model_id = models.CharField(max_length=128)
    version = models.CharField(max_length=128)
    amounts = models.JSONField()
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    period_start = models.BigIntegerField()
    period_end = models.BigIntegerField()
    checked_at = models.BigIntegerField()
    limite = models.BigIntegerField()

    class Meta:
        unique_together = [('model_id', 'version')]
