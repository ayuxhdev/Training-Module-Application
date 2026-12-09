"""Training-linked competency evidence and employee development follow-ups."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from config.model_utils import TimestampedModel, protect_delete, require


class TrainingCompetencyObservation(TimestampedModel):
    class Phase(models.TextChoices):
        BASELINE = "BASELINE", _("Baseline")
        POST = "POST", _("After training")

    assignment = models.ForeignKey("training.TrainingAssignment", on_delete=models.PROTECT)
    competency = models.ForeignKey("organization.Competency", on_delete=models.PROTECT)
    evaluator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    phase = models.CharField(max_length=8, choices=Phase.choices)
    evaluated_on = models.DateField()
    observed_value = models.PositiveSmallIntegerField()
    observations = models.TextField(max_length=4000, blank=True)
    scale = models.ForeignKey("organization.RatingScale", on_delete=models.PROTECT)
    scale_name_snapshot = models.CharField(max_length=120)
    competency_name_snapshot = models.CharField(max_length=120)
    rating_options = models.JSONField()
    expected_value = models.PositiveSmallIntegerField()
    expected_label = models.CharField(max_length=120)
    corrects = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="correction",
    )
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-evaluated_on", "-pk"]
        permissions = [
            ("view_competency_development", "Can view scoped competency development"),
            ("view_company_competency_development", "Can view company-wide competency development"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "competency", "phase", "revision"], name="competency_evidence_revision",
            ),
            models.CheckConstraint(
                condition=Q(revision=1, corrects__isnull=True) | Q(revision__gt=1, corrects__isnull=False),
                name="competency_evidence_revision_link",
            ),
        ]

    @property
    def observed_label(self):
        return next(option["label"] for option in self.rating_options if option["value"] == self.observed_value)

    def clean(self):
        super().clean()
        self.require_frozen(self.original())
        require(
            self.observed_value in {option["value"] for option in self.rating_options},
            _("Choose a level from the recorded rating scale."),
        )
        if self.corrects_id:
            previous = self.corrects
            require(
                self.assignment_id == previous.assignment_id
                and self.competency_id == previous.competency_id
                and self.phase == previous.phase
                and self.revision == previous.revision + 1,
                _("A correction must reference the previous revision of the same evaluation."),
            )

    def validate_delete(self):
        protect_delete(_("Training evaluation history cannot be deleted."))


class DevelopmentFollowUp(TimestampedModel):
    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pending")
        COMPLETED = "COMPLETED", _("Completed")
        CANCELLED = "CANCELLED", _("Cancelled")

    employee = models.ForeignKey("organization.Employee", on_delete=models.PROTECT)
    competency = models.ForeignKey("organization.Competency", on_delete=models.PROTECT, blank=True, null=True)
    assignment = models.ForeignKey("training.TrainingAssignment", on_delete=models.PROTECT, blank=True, null=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=160)
    objective = models.TextField(max_length=4000)
    scheduled_for = models.DateField()
    interval_days = models.PositiveSmallIntegerField(blank=True, null=True)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.PENDING)
    observations = models.TextField(max_length=4000, blank=True)
    recommendation = models.TextField(max_length=4000, blank=True)
    resolved_at = models.DateTimeField(blank=True, null=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", blank=True, null=True,
    )

    class Meta:
        ordering = ["scheduled_for", "pk"]
        permissions = [
            ("manage_development_followups", "Can plan and cancel employee development follow-ups"),
            ("review_development_followups", "Can complete assigned development follow-ups"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(status="PENDING", resolved_at__isnull=True, resolved_by__isnull=True)
                    | Q(status__in=["COMPLETED", "CANCELLED"], resolved_at__isnull=False, resolved_by__isnull=False)
                ),
                name="development_followup_resolution",
            ),
        ]

    def clean(self):
        super().clean()
        old = self.original()
        if old and old.status != self.Status.PENDING:
            self.require_frozen(old)
        else:
            self.require_unchanged(old, [
                "employee_id", "competency_id", "assignment_id", "created_by_id", "reviewer_id",
                "title", "objective", "scheduled_for", "interval_days",
            ])
        if self.assignment_id:
            require(
                self.assignment.employee_id == self.employee_id,
                _("Choose an assignment that belongs to this employee."),
            )
        if self.status != self.Status.PENDING:
            require(bool(self.observations.strip()), _("Record review observations or a cancellation reason."))
        if not old:
            require(self.status == self.Status.PENDING, _("New follow-ups must be pending."))

    def validate_delete(self):
        protect_delete(_("Development follow-up history cannot be deleted."))
