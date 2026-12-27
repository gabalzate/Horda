"""Cada evento de edición conserva la versión íntegra de la pregunta."""

from django.db import models
from django.db.models.functions import Now


class QuestionEvent(models.Model):
    event_id = models.CharField(max_length=128, primary_key=True)
    project_id = models.CharField(max_length=128)
    question_id = models.CharField(max_length=128)
    version = models.PositiveIntegerField()
    text = models.TextField()
    author_id = models.CharField(max_length=128)
    origin = models.TextField()
    rule_id = models.CharField(max_length=128)
    rule_version = models.PositiveIntegerField()
    reason = models.TextField()
    run_id = models.CharField(max_length=128, null=True, blank=True)
    recorded_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project_id", "question_id", "version"],
                name="unique_question_version",
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=1, rule_version__gte=1),
                name="positive_question_and_rule_versions",
            ),
        ]

    @property
    def action(self):
        return "create" if self.version == 1 else "edit"


class StudyProtocol(models.Model):
    """La versión fija el contenido y las circunstancias de su registro."""

    project_id = models.CharField(max_length=128)
    revision = models.PositiveIntegerField()
    version = models.CharField(max_length=128)
    document = models.TextField()
    author_id = models.CharField(max_length=128)
    reason = models.TextField()
    affected_questions = models.TextField()
    changed_analyses = models.TextField()
    recorded_at = models.DateTimeField(db_default=Now(), editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project_id", "revision"], name="study_revision"),
            models.UniqueConstraint(fields=["project_id", "version"], name="study_version"),
            models.CheckConstraint(condition=models.Q(revision__gte=1), name="positive_study_revision"),
        ]


class TrialStart(models.Model):
    """Inicio de T024 sin proyecto activado. T031 usa el historial del proyecto."""

    project_id = models.CharField(max_length=128, primary_key=True)
    started_at = models.FloatField()
    preregistered = models.BooleanField()
    initial_version = models.CharField(max_length=128, null=True)
    expired = models.BooleanField(default=False)
