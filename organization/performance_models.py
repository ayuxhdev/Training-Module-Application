"""Historical performance evaluations and their training recommendations."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from config.model_utils import TimestampedModel, protect_delete, require


class PerformanceConfiguration(TimestampedModel):
    class Meta:
        abstract = True

    def delete(self, *args, **kwargs):
        protect_delete("Deactivate performance configuration instead of deleting it.")


class RatingScale(PerformanceConfiguration):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "pk"]
        permissions = [("configure_performance", "Can configure performance competencies and training mappings")]

    def __str__(self):
        return self.name


class RatingLevel(PerformanceConfiguration):
    scale = models.ForeignKey(RatingScale, on_delete=models.PROTECT, related_name="levels")
    value = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=120)

    class Meta:
        ordering = ["scale_id", "value", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["scale", "value"], name="perf_unique_rating_value"),
        ]

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["scale_id", "value"])
        require(bool(self.label and self.label.strip()), "Enter a rating level label.")

    def __str__(self):
        return f"{self.scale.name}: {self.label} ({self.value})"


class Competency(PerformanceConfiguration):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class JobRoleCompetencyTarget(PerformanceConfiguration):
    job_role = models.ForeignKey("organization.JobRole", on_delete=models.PROTECT, related_name="competency_targets")
    competency = models.ForeignKey(Competency, on_delete=models.PROTECT, related_name="role_targets")
    expected_level = models.ForeignKey(RatingLevel, on_delete=models.PROTECT, related_name="role_targets")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["job_role_id", "competency_id", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["job_role", "competency"], name="perf_unique_role_target"),
        ]

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["job_role_id", "competency_id"])

    def __str__(self):
        return f"{self.job_role} — {self.competency}"


class TrainingCompetencyMapping(PerformanceConfiguration):
    training = models.ForeignKey("training.Training", on_delete=models.PROTECT, related_name="competency_mappings")
    competency = models.ForeignKey(Competency, on_delete=models.PROTECT, related_name="training_mappings")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["competency_id", "training_id", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["training", "competency"], name="perf_unique_training_mapping"),
        ]

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["training_id", "competency_id"])

    def __str__(self):
        return f"{self.competency} — {self.training}"


class PerformanceEvaluation(TimestampedModel):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        FINALIZED = "FINALIZED", "Finalized"

    employee = models.ForeignKey(
        "organization.Employee", on_delete=models.PROTECT, related_name="performance_evaluations",
    )
    evaluator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="authored_performance_evaluations",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="nominated_performance_evaluations",
    )
    period_start = models.DateField()
    period_end = models.DateField()
    job_role_name_snapshot = models.CharField(max_length=120, editable=False)
    remarks = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    draft_revision = models.PositiveIntegerField(default=1)
    finalized_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-period_end", "-pk"]
        permissions = [
            ("evaluate_employees", "Can record and finalize employee evaluations"),
            ("view_company_performance", "Can access company-wide employee performance records"),
            ("review_training_needs", "Can approve or reject training needs"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(period_end__gte=F("period_start")), name="perf_evaluation_period"),
            models.UniqueConstraint(fields=["employee", "period_start", "period_end"], name="perf_unique_employee_period"),
            models.CheckConstraint(
                condition=Q(reviewer__isnull=True) | ~Q(reviewer=F("evaluator")), name="perf_distinct_evaluator_reviewer",
            ),
            models.CheckConstraint(
                condition=Q(status="DRAFT", finalized_at__isnull=True) | Q(status="FINALIZED", finalized_at__isnull=False),
                name="perf_evaluation_status_time",
            ),
        ]

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, [
            "employee_id", "evaluator_id", "reviewer_id", "period_start", "period_end", "job_role_name_snapshot",
        ])
        require(isinstance(self.draft_revision, int) and self.draft_revision >= 1, "Invalid draft revision.")
        if old and old.status == self.Status.FINALIZED:
            self.require_frozen(old)
        elif self.status == self.Status.FINALIZED:
            require(old is not None and self.items.exists(), "Save evaluation criteria before finalizing.")
            require(
                not self.items.filter(observed_value__isnull=True).exists(),
                "Record an observation for every competency before finalizing.",
            )

    def delete(self, *args, **kwargs):
        protect_delete("Performance evaluation history cannot be deleted.")

    def __str__(self):
        return f"{self.employee} ({self.period_start} to {self.period_end})"


class EvaluationCompetency(TimestampedModel):
    evaluation = models.ForeignKey(PerformanceEvaluation, on_delete=models.PROTECT, related_name="items")
    competency = models.ForeignKey(Competency, on_delete=models.PROTECT, related_name="evaluation_items")
    competency_name_snapshot = models.CharField(max_length=120, editable=False)
    competency_description_snapshot = models.TextField(blank=True, editable=False)
    scale_id_snapshot = models.PositiveBigIntegerField(null=True, editable=False)
    scale_name_snapshot = models.CharField(max_length=120, editable=False)
    expected_value = models.PositiveSmallIntegerField(editable=False)
    expected_label = models.CharField(max_length=120, editable=False)
    rating_options = models.JSONField(editable=False)
    observed_value = models.PositiveSmallIntegerField(null=True, blank=True)
    evidence = models.TextField(blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["competency_name_snapshot", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["evaluation", "competency"], name="perf_unique_evaluation_criterion"),
        ]

    @property
    def gap(self):
        return max(0, self.expected_value - self.observed_value) if self.observed_value is not None else None

    @property
    def observed_label(self):
        return next((item["label"] for item in self.rating_options if item["value"] == self.observed_value), "")

    def lock_parents(self, using):
        self.evaluation = PerformanceEvaluation.objects.using(using).select_for_update().get(pk=self.evaluation_id)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), [
            "evaluation_id", "competency_id", "competency_name_snapshot", "competency_description_snapshot",
            "scale_id_snapshot", "scale_name_snapshot", "expected_value", "expected_label", "rating_options",
        ])
        require(
            self.evaluation.status == PerformanceEvaluation.Status.DRAFT,
            "Finalized evaluation criteria and observations cannot be edited.",
        )
        if self.observed_value is not None:
            require(
                type(self.observed_value) is int and any(
                    option["value"] == self.observed_value for option in self.rating_options
                ),
                "Choose an observed level from this evaluation's rating scale.",
            )

    def delete(self, *args, **kwargs):
        protect_delete("Performance evaluation criteria cannot be deleted.")


class TrainingNeed(TimestampedModel):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending review"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    evaluation_item = models.ForeignKey(EvaluationCompetency, on_delete=models.PROTECT, related_name="training_needs")
    training = models.ForeignKey("training.Training", on_delete=models.PROTECT, related_name="performance_needs")
    reason = models.TextField(editable=False)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="reviewed_training_needs",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_remarks = models.TextField(blank=True)
    assignment = models.ForeignKey(
        "training.TrainingAssignment", on_delete=models.PROTECT, null=True, blank=True, related_name="performance_needs",
    )

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(fields=["evaluation_item", "training"], name="perf_unique_training_need"),
            models.CheckConstraint(
                condition=(
                    Q(status="PENDING", reviewed_by__isnull=True, reviewed_at__isnull=True, assignment__isnull=True)
                    | Q(status="APPROVED", reviewed_by__isnull=False, reviewed_at__isnull=False, assignment__isnull=False)
                    | Q(status="REJECTED", reviewed_by__isnull=False, reviewed_at__isnull=False, assignment__isnull=True)
                ),
                name="perf_training_need_review_state",
            ),
        ]

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, ["evaluation_item_id", "training_id", "reason"])
        if old and old.status != self.Status.PENDING:
            self.require_frozen(old)
        item = self.evaluation_item
        evaluation = item.evaluation
        require(
            evaluation.status == PerformanceEvaluation.Status.FINALIZED and bool(item.gap),
            "Training needs require a finalized competency gap.",
        )
        if self.reviewed_by_id:
            require(
                self.reviewed_by_id not in {evaluation.evaluator_id, evaluation.employee.user_id},
                "An evaluation author or subject cannot review this training need.",
            )
        if self.assignment_id:
            require(
                self.assignment.employee_id == evaluation.employee_id
                and self.assignment.training_version.training_id == self.training_id,
                "The assignment must belong to the evaluation employee and recommended training.",
            )

    def delete(self, *args, **kwargs):
        protect_delete("Training need decisions cannot be deleted.")
