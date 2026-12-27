"""Archivo versionado de evidencia. Su procedencia es el evento exacto de la pregunta."""

from django.db import models
from django.db.models.functions import Now


class Evidence(models.Model):
    artifact_id = models.CharField(max_length=128)
    version = models.PositiveIntegerField()
    event = models.ForeignKey("telemetria.QuestionEvent", on_delete=models.PROTECT)
    digest = models.CharField(max_length=64)
    size = models.PositiveBigIntegerField()
    recorded_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["artifact_id", "version"], name="unique_evidence_version",
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=1, artifact_id__regex=r"\S"),
                name="valid_evidence_key",
            ),
            models.CheckConstraint(
                condition=models.Q(digest__regex=r"^[0-9a-f]{64}\Z"),
                name="valid_evidence_sha256",
            ),
        ]
