"""Structured workforce development with protected referenced history."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from config.model_utils import TimestampedModel, protect_delete, require


class DevelopmentPlan(TimestampedModel):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", _("Draft")
        REVIEW = "REVIEW", _("In review")
        APPROVED = "APPROVED", _("Approved")
        ACTIVE = "ACTIVE", _("Active")
        COMPLETED = "COMPLETED", _("Completed")
        CANCELLED = "CANCELLED", _("Cancelled")

    employee = models.ForeignKey("organization.Employee", on_delete=models.PROTECT, related_name="development_plans")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_development_plans")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reviewed_development_plans")
    period_start = models.DateField()
    period_end = models.DateField()
    title = models.CharField(max_length=160)
    objectives = models.TextField(max_length=4000)
    review_notes = models.TextField(blank=True, max_length=4000)
    status = models.CharField(max_length=10, choices=Status, default=Status.DRAFT)

    class Meta:
        ordering = ["-period_end", "-pk"]
        permissions = [
            ("view_company_development", "Can access company employee development records"),
            ("manage_development_plans", "Can manage development plans"),
            ("review_development_plans", "Can review and decide development plans"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(period_end__gte=F("period_start")), name="dev_plan_period_order"),
            models.CheckConstraint(condition=~Q(owner=F("reviewer")), name="dev_plan_distinct_reviewer"),
        ]

    def clean(self):
        super().clean()
        old = self.original()
        require(self.title.strip() and self.objectives.strip(), _("Enter a plan title and development objectives."))
        self.require_unchanged(old, ("employee_id", "owner_id", "reviewer_id", "period_start", "period_end"))
        if old is None:
            require(self.status == self.Status.DRAFT, _("A new development plan must be a draft."))
            return
        transitions = {
            self.Status.DRAFT: (self.Status.REVIEW, self.Status.CANCELLED),
            self.Status.REVIEW: (self.Status.DRAFT, self.Status.APPROVED, self.Status.CANCELLED),
            self.Status.APPROVED: (self.Status.ACTIVE, self.Status.CANCELLED),
            self.Status.ACTIVE: (self.Status.COMPLETED, self.Status.CANCELLED),
        }
        if old.status in (self.Status.COMPLETED, self.Status.CANCELLED):
            self.require_frozen(old)
        elif old.status != self.Status.DRAFT:
            self.require_unchanged(old, ("title", "objectives"))
        require(
            self.status == old.status or self.status in transitions.get(old.status, ()),
            _("This development plan cannot move to the selected status."),
        )

    def validate_delete(self):
        protect_delete(_("Development plan history cannot be deleted."))

    def __str__(self):
        return self.title


class DevelopmentMilestone(TimestampedModel):
    class Status(models.TextChoices):
        PLANNED = "PLANNED", _("Planned")
        IN_PROGRESS = "IN_PROGRESS", _("In progress")
        COMPLETED = "COMPLETED", _("Completed")

    plan = models.ForeignKey(DevelopmentPlan, on_delete=models.PROTECT, related_name="milestones")
    title = models.CharField(max_length=160)
    activity = models.TextField(max_length=4000)
    competency = models.ForeignKey("organization.Competency", on_delete=models.PROTECT, null=True, blank=True)
    training_need = models.ForeignKey("organization.TrainingNeed", on_delete=models.PROTECT, null=True, blank=True)
    training = models.ForeignKey("training.Training", on_delete=models.PROTECT, null=True, blank=True)
    assignment = models.ForeignKey("training.TrainingAssignment", on_delete=models.PROTECT, null=True, blank=True)
    target_date = models.DateField()
    status = models.CharField(max_length=12, choices=Status, default=Status.PLANNED)
    progress_notes = models.TextField(blank=True, max_length=4000)

    class Meta:
        ordering = ["target_date", "pk"]

    def lock_parents(self, using):
        self.plan = DevelopmentPlan.objects.using(using).select_for_update().get(pk=self.plan_id)

    def clean(self):
        super().clean()
        old = self.original()
        if old:
            self.require_unchanged(old, ("plan_id",))
            if old.status == self.Status.COMPLETED or self.plan.status in (
                DevelopmentPlan.Status.REVIEW, DevelopmentPlan.Status.APPROVED,
                DevelopmentPlan.Status.COMPLETED, DevelopmentPlan.Status.CANCELLED,
            ):
                self.require_frozen(old)
            elif self.plan.status == DevelopmentPlan.Status.DRAFT:
                self.require_unchanged(old, ("status", "progress_notes", "assignment_id"))
            else:
                self.require_unchanged(old, ("title", "activity", "competency_id", "training_need_id", "training_id", "target_date"))
        require(self.title.strip() and self.activity.strip(), _("Enter a milestone title and activity."))
        require(
            self.target_date is not None and self.plan.period_start <= self.target_date <= self.plan.period_end,
            _("The target date must fall within the plan period."),
        )
        if not old:
            require(
                self.plan.status == DevelopmentPlan.Status.DRAFT and self.status == self.Status.PLANNED,
                _("Add milestones only to a draft plan."),
            )
        if self.training_need_id:
            item = self.training_need.evaluation_item
            require(
                item.evaluation.employee_id == self.plan.employee_id
                and (not self.competency_id or item.competency_id == self.competency_id)
                and self.training_id == self.training_need.training_id,
                _("Choose a training recommendation that matches this employee and milestone."),
            )
        if self.assignment_id:
            assignment = self.assignment
            require(
                self.training_id and assignment.employee_id == self.plan.employee_id
                and assignment.training_version.training_id == self.training_id,
                _("Choose assignment evidence that belongs to this employee and training."),
            )
        if self.status == self.Status.COMPLETED and self.training_id:
            require(
                self.assignment_id and self.assignment.status == self.assignment.Status.COMPLETED,
                _("Complete the training assignment before marking this milestone complete."),
            )

    def validate_delete(self):
        require(self.plan.status == DevelopmentPlan.Status.DRAFT, _("Approved milestones cannot be deleted."))


class TrainingRequest(TimestampedModel):
    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pending review")
        WAITING = "WAITING", _("Awaiting a training course")
        APPROVED = "APPROVED", _("Approved")
        REJECTED = "REJECTED", _("Rejected")

    employee = models.ForeignKey("organization.Employee", on_delete=models.PROTECT, related_name="training_requests")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="submitted_training_requests")
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="decided_training_requests",
    )
    training = models.ForeignKey("training.Training", on_delete=models.PROTECT, null=True, blank=True)
    requested_title = models.CharField(max_length=160, blank=True)
    justification = models.TextField(max_length=4000)
    competency = models.ForeignKey("organization.Competency", on_delete=models.PROTECT, null=True, blank=True)
    milestone = models.ForeignKey(DevelopmentMilestone, on_delete=models.PROTECT, null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(max_length=4000, blank=True)
    assignment = models.ForeignKey("training.TrainingAssignment", on_delete=models.PROTECT, null=True, blank=True)
    # NULL on a resolved request so it no longer prevents a later request.
    open_key = models.CharField(max_length=64, null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        permissions = [
            ("nominate_training", "Can nominate employees for training"),
            ("review_training_requests", "Can approve or reject training requests"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["employee", "open_key"], name="dev_unique_active_request"),
            models.CheckConstraint(
                condition=(Q(status__in=["PENDING", "WAITING"], open_key__isnull=False)
                           | Q(status__in=["APPROVED", "REJECTED"], open_key__isnull=True)),
                name="dev_request_status_key",
            ),
            models.CheckConstraint(
                condition=(Q(status="APPROVED", assignment__isnull=False)
                           | ~Q(status="APPROVED") & Q(assignment__isnull=True)),
                name="dev_request_assignment",
            ),
        ]

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, (
            "employee_id", "requested_by_id", "requested_title", "justification", "competency_id", "milestone_id",
        ))
        require(self.training_id or self.requested_title.strip(), _("Choose a course or describe the training need."))
        require(self.justification.strip(), _("Explain why this training is needed."))
        if self.milestone_id:
            require(self.milestone.plan.employee_id == self.employee_id, _("Choose a milestone for this employee."))
        if self.reviewer_id:
            require(
                self.reviewer_id not in (self.requested_by_id, self.employee.user_id),
                _("You cannot approve or reject your own request or a request for yourself."),
            )
        if old is None:
            require(self.status == self.Status.PENDING, _("A new training request must be pending review."))
        elif old.status in (self.Status.APPROVED, self.Status.REJECTED):
            self.require_frozen(old)
        if self.status != self.Status.PENDING:
            require(self.reviewer_id and self.reviewed_at and self.reason.strip(), _("A training decision requires a reviewer and reason."))
        if old and old.training_id:
            self.require_unchanged(old, ("training_id",))
        if self.assignment_id:
            require(
                self.assignment.employee_id == self.employee_id and self.assignment.training_version.training_id == self.training_id,
                _("The assignment does not match this request."),
            )

    def validate_delete(self):
        protect_delete(_("Training request history cannot be deleted."))


class LearningPath(TimestampedModel):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", _("Draft")
        PUBLISHED = "PUBLISHED", _("Published")
        RETIRED = "RETIRED", _("Retired")

    title = models.CharField(max_length=160)
    description = models.TextField(max_length=4000, blank=True)
    title_hi = models.CharField(max_length=160, blank=True)
    description_hi = models.TextField(max_length=4000, blank=True)
    eligible_role = models.ForeignKey("organization.JobRole", on_delete=models.PROTECT, null=True, blank=True)
    previous_revision = models.OneToOneField("self", on_delete=models.PROTECT, null=True, blank=True, related_name="next_revision")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    status = models.CharField(max_length=10, choices=Status, default=Status.DRAFT)

    class Meta:
        ordering = ["title", "pk"]
        permissions = [
            ("configure_learning_paths", "Can make and publish learning paths and prerequisites"),
            ("enroll_learning_paths", "Can enroll eligible employees in learning paths"),
        ]

    def clean(self):
        super().clean()
        old = self.original()
        require(self.title.strip(), _("Enter a learning path title."))
        if self.previous_revision_id:
            require(
                self.previous_revision_id != self.pk and self.previous_revision.status != self.Status.DRAFT,
                _("Select a published or retired previous revision."),
            )
        self.require_unchanged(old, ("created_by_id", "previous_revision_id"))
        if old and old.status != self.Status.DRAFT:
            self.require_frozen(old, except_fields=("status",))
            require(
                self.status == old.status or old.status == self.Status.PUBLISHED and self.status == self.Status.RETIRED,
                _("Only a published learning path can be retired."),
            )
        elif self.status != self.Status.DRAFT:
            require(old is not None and self.status == self.Status.PUBLISHED, _("Save a draft before publishing."))
            require(self.steps.filter(is_required=True).exists(), _("Add at least one required learning step."))
            if self.eligible_role_id:
                require(self.eligible_role.is_active, _("Choose an active eligible job role."))
            require(
                not self.steps.exclude(training_version__status="PUBLISHED", training_version__training__is_active=True).exists(),
                _("Every learning step needs active, published training."),
            )

    def validate_delete(self):
        protect_delete(_("Learning path history cannot be deleted."))

    def __str__(self):
        return self.title


class LearningPathStep(TimestampedModel):
    path = models.ForeignKey(LearningPath, on_delete=models.PROTECT, related_name="steps")
    training_version = models.ForeignKey("training.TrainingVersion", on_delete=models.PROTECT)
    position = models.PositiveIntegerField()
    is_required = models.BooleanField(default=True)

    class Meta:
        ordering = ["position", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["path", "position"], name="dev_path_position_unique"),
            models.UniqueConstraint(fields=["path", "training_version"], name="dev_path_version_unique"),
            models.CheckConstraint(condition=Q(position__gt=0), name="dev_path_positive_position"),
        ]

    def lock_parents(self, using):
        self.path = LearningPath.objects.using(using).select_for_update().get(pk=self.path_id)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ("path_id",))
        require(self.path.status == LearningPath.Status.DRAFT, _("Published learning steps cannot be changed."))
        require(self.training_version.status == "PUBLISHED" and self.training_version.training.is_active,
                _("Choose an active, published training version."))

    def validate_delete(self):
        require(self.path.status == LearningPath.Status.DRAFT, _("Published learning steps cannot be deleted."))


class LearningPathEnrollment(TimestampedModel):
    employee = models.ForeignKey("organization.Employee", on_delete=models.PROTECT, related_name="learning_path_enrollments")
    path = models.ForeignKey(LearningPath, on_delete=models.PROTECT, related_name="enrollments")
    enrolled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    role_at_enrollment = models.ForeignKey("organization.JobRole", on_delete=models.PROTECT)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["employee", "path"], name="dev_unique_path_enrollment")]

    def clean(self):
        super().clean()
        old = self.original()
        if old:
            self.require_frozen(old)
        else:
            require(self.path.status == LearningPath.Status.PUBLISHED, _("Choose a published learning path."))
            require(
                self.employee.is_active and self.role_at_enrollment_id == self.employee.job_role_id
                and self.path.eligible_role_id in (None, self.role_at_enrollment_id),
                _("This employee is not eligible for the learning path."),
            )

    def validate_delete(self):
        protect_delete(_("Learning path enrollment history cannot be deleted."))


class TrainingPrerequisite(TimestampedModel):
    training = models.ForeignKey("training.Training", on_delete=models.PROTECT, related_name="prerequisite_links")
    required_training = models.ForeignKey("training.Training", on_delete=models.PROTECT, related_name="unlocks_training_links")
    configured_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["training_id", "required_training_id"]
        constraints = [
            models.UniqueConstraint(fields=["training", "required_training"], name="dev_training_requirement_key"),
            models.CheckConstraint(condition=~Q(training=F("required_training")), name="dev_training_no_self_prereq"),
        ]

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ("training_id", "required_training_id", "configured_by_id"))
        require(self.training_id != self.required_training_id, _("Training cannot be its own prerequisite."))

    def validate_delete(self):
        protect_delete(_("Deactivate training prerequisites instead of deleting them."))
