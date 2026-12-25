from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from config.model_utils import TimestampedModel, protect_delete, require
from .video_uploads import MAX_VIDEO_BYTES, VIDEO_EXTENSIONS, has_video_signature


VIDEO_HEARTBEAT_TOLERANCE = Decimal("2.0")


class Training(TimestampedModel):
    code = models.CharField(max_length=40, unique=True)
    catalog_title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=120, blank=True, default="")
    target_job_roles = models.ManyToManyField(
        "organization.JobRole",
        blank=True,
        related_name="targeted_trainings",
    )
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="created_trainings")

    def delete(self, *args, **kwargs):
        protect_delete("Archive trainings instead of deleting them.")

    def __str__(self):
        return self.catalog_title


def latest_published_version_for_versions(versions):
    """Return the highest-numbered published TrainingVersion from an iterable."""
    return max(
        (version for version in versions if version.status == TrainingVersion.Status.PUBLISHED),
        key=lambda version: (version.version_number, version.pk or 0),
        default=None,
    )


def latest_published_version_ids(queryset):
    """Return the latest published version PK per training from an eligible queryset."""
    return set(_latest_published_versions_by_training(queryset).values())


def _latest_published_versions_by_training(queryset):
    latest_by_training = {}
    for pk, training_id, version_number in queryset.values_list("pk", "training_id", "version_number"):
        key = (version_number, pk)
        current = latest_by_training.get(training_id)
        if current is None or key > current[0]:
            latest_by_training[training_id] = (key, pk)
    return {training_id: entry[1] for training_id, entry in latest_by_training.items()}


def format_selectable_version_label(version, *, latest_version_ids, include_status=False):
    """Label an eligible published version, distinguishing the latest from older versions."""
    freshness = _("Latest") if version.pk in latest_version_ids else _("Older published")
    if include_status:
        return (
            f"{version.training.catalog_title} — {version.title} "
            f"(v{version.version_number}, {version.get_status_display()} · {freshness})"
        )
    return f"{version.training.catalog_title} — {version.title} (v{version.version_number}, {freshness})"


def configure_latest_version_field(field, queryset, *, set_default=True, include_status=False, training_id=None):
    """Order eligible published versions newest-first, label latest vs older, and default new selections."""
    ordered = queryset.order_by("training__catalog_title", "training_id", "-version_number", "-pk")
    field.queryset = ordered
    latest_by_training = _latest_published_versions_by_training(ordered)
    latest_ids = set(latest_by_training.values())
    field.label_from_instance = lambda version: format_selectable_version_label(
        version, latest_version_ids=latest_ids, include_status=include_status,
    )
    if set_default and field.initial is None:
        if training_id is not None:
            field.initial = latest_by_training.get(training_id)
        elif len(latest_by_training) == 1:
            field.initial = next(iter(latest_by_training.values()))
    return latest_ids


class TrainingVersion(TimestampedModel):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", gettext_lazy("Draft")
        PUBLISHED = "PUBLISHED", gettext_lazy("Published")
        RETIRED = "RETIRED", gettext_lazy("Retired")

    class DeliveryType(models.TextChoices):
        DIGITAL = "DIGITAL", "Digital (self-paced)"
        PHYSICAL = "PHYSICAL", "Physical (instructor-led)"
        HYBRID = "HYBRID", "Hybrid (blended)"

    training = models.ForeignKey(Training, on_delete=models.PROTECT, related_name="versions")
    version_number = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    learning_objectives = models.TextField(blank=True)
    change_summary = models.TextField(blank=True)
    delivery_type = models.CharField(max_length=10, choices=DeliveryType, default=DeliveryType.DIGITAL)
    revised_final = models.BooleanField(default=False, editable=False)
    uses_premium_certificate = models.BooleanField(default=False, editable=False)
    physical_delivery_notes = models.TextField(blank=True, default="")
    attendance_required = models.BooleanField(default=False)
    practical_evaluation_criteria = models.TextField(blank=True, default="")
    practical_maximum_marks = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    practical_passing_marks = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    status = models.CharField(max_length=12, choices=Status, default=Status.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name="published_training_versions")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="created_training_versions")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["training", "version_number"], name="unique_training_version"),
            models.CheckConstraint(condition=Q(version_number__gte=1), name="training_version_positive"),
            models.CheckConstraint(condition=(Q(status="DRAFT", published_at__isnull=True, published_by__isnull=True) |
                Q(status__in=["PUBLISHED", "RETIRED"], published_at__isnull=False, published_by__isnull=False)),
                name="training_publication_fields"),
        ]
        indexes = [models.Index(fields=["training", "status"], name="training_version_status_idx")]

    @property
    def uses_digital_delivery(self):
        return self.delivery_type in (self.DeliveryType.DIGITAL, self.DeliveryType.HYBRID)

    @property
    def uses_physical_delivery(self):
        return self.delivery_type in (self.DeliveryType.PHYSICAL, self.DeliveryType.HYBRID)

    @property
    def requires_practical_evaluation(self):
        return self.practical_maximum_marks is not None

    def validate_physical_configuration(self):
        if not self.uses_physical_delivery:
            return
        require(bool(self.physical_delivery_notes.strip()), "Enter physical training instructions.")
        has_criteria = bool(self.practical_evaluation_criteria.strip())
        has_maximum = self.practical_maximum_marks is not None
        has_minimum = self.practical_passing_marks is not None
        if has_criteria or has_maximum or has_minimum:
            require(has_criteria and has_maximum and has_minimum,
                    "Set practical evaluation criteria, maximum marks, and passing marks.")
            require(
                all(isinstance(value, Decimal) and value.is_finite()
                    for value in (self.practical_maximum_marks, self.practical_passing_marks))
                and 0 < self.practical_passing_marks <= self.practical_maximum_marks,
                "Practical passing marks must be positive and cannot exceed maximum marks.",
            )
        require(self.attendance_required or self.requires_practical_evaluation,
                "Require attendance, practical evaluation, or both.")

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, ["training_id", "version_number"])
        if old and old.status != self.Status.DRAFT:
            self.require_frozen(old, except_fields=["status"])
            require(self.status == old.status or (old.status == self.Status.PUBLISHED and self.status == self.Status.RETIRED),
                    "Published versions may only transition to retired.")
        elif self.status == self.Status.DRAFT:
            require(not self.revised_final, "Examination policy is set during publication.")
            require(not self.uses_premium_certificate, "Certificate policy is set during publication.")
        else:
            require(self.status == self.Status.PUBLISHED and self.pk, "Create a draft before publishing.")
            self.validate_publication_configuration()
            self.revised_final = self.uses_digital_delivery
            self.uses_premium_certificate = True

    def validate_publication_configuration(self, *, before_freeze=False):
        """Check the saved curriculum without changing its lifecycle or issuing writes."""
        from .localization import validate_hindi_publication

        self.validate_physical_configuration()
        require(
            self.requires_practical_evaluation or not self.practical_checklist.exists(),
            _("Remove the draft checklist or enable practical evaluation before publishing."),
        )
        if self.uses_digital_delivery:
            require(self.assessments.filter(kind="FINAL").count() == 1,
                    "Publication requires exactly one final assessment.")
            require(self.modules.exists(), "Publication requires at least one module.")
            for module in self.modules.all():
                require(module.lessons.exists(), "Every published module must contain a lesson.")
                for lesson in module.lessons.all():
                    lesson.full_clean()
            for assessment in self.assessments.all():
                assessment.validate_for_publication(advanced=True, before_freeze=before_freeze)
        else:
            require(not self.modules.exists() and not self.assessments.exists(),
                    "Physical-only training cannot include online lessons or assessments. Choose Hybrid to keep them.")
        validate_hindi_publication(self)

    def validate_delete(self):
        require(self.original().status == self.Status.DRAFT, "Published training versions cannot be deleted.")

    def __str__(self):
        return f"{self.title} v{self.version_number}"


class VersionContent(TimestampedModel):
    """Children share the version lock used by publication."""
    class Meta:
        abstract = True

    def get_version_id(self):
        raise NotImplementedError

    def lock_parents(self, using):
        TrainingVersion.objects.using(using).select_for_update().get(pk=self.get_version_id())

    def clean(self):
        super().clean()
        version = TrainingVersion.objects.get(pk=self.get_version_id())
        require(version.status == TrainingVersion.Status.DRAFT, "Published curriculum is immutable; create a new version.")

    def validate_delete(self):
        require(TrainingVersion.objects.get(pk=self.get_version_id()).status == TrainingVersion.Status.DRAFT,
                "Published curriculum cannot be deleted.")


class Module(VersionContent):
    training_version = models.ForeignKey(TrainingVersion, on_delete=models.PROTECT, related_name="modules")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    position = models.PositiveIntegerField(validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["position"]
        constraints = [models.UniqueConstraint(fields=["training_version", "position"], name="unique_module_position"),
                       models.CheckConstraint(condition=Q(position__gte=1), name="module_position_positive")]

    def get_version_id(self):
        return self.training_version_id

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["training_version_id"])


class VideoAssetDuration(models.Model):
    """Server-probed playback metadata for the bytes identified by a video checksum."""

    checksum = models.CharField(max_length=64, primary_key=True)
    duration_ms = models.PositiveBigIntegerField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(condition=Q(duration_ms__gt=0), name="video_asset_duration_positive"),
        ]


def load_video_durations(lessons, *, using=None):
    videos = [lesson for lesson in lessons if lesson.video_checksum]
    if not videos:
        return
    durations = dict(VideoAssetDuration.objects.using(using or videos[0]._state.db).filter(
        checksum__in={lesson.video_checksum for lesson in videos},
    ).values_list("checksum", "duration_ms"))
    for lesson in videos:
        lesson._verified_duration_ms = durations.get(lesson.video_checksum)


class Lesson(VersionContent):
    class ContentType(models.TextChoices):
        VIDEO = "VIDEO", "Video"
        TEXT = "TEXT", "Written lesson"

    module = models.ForeignKey(Module, on_delete=models.PROTECT, related_name="lessons")
    title = models.CharField(max_length=200)
    position = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    content_type = models.CharField(max_length=5, choices=ContentType)
    body = models.TextField(blank=True)
    video_file = models.FileField(upload_to="training/videos/%Y/%m/", max_length=255, blank=True)
    video_duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    video_checksum = models.CharField(max_length=64, blank=True)
    is_required = models.BooleanField(default=True)
    minimum_watch_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("90.00"),
                                               validators=[MinValueValidator(0), MaxValueValidator(100)])

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["module", "position"], name="unique_lesson_position"),
            models.CheckConstraint(condition=Q(position__gte=1), name="lesson_position_positive"),
            models.CheckConstraint(condition=Q(minimum_watch_percent__gte=0, minimum_watch_percent__lte=100), name="lesson_watch_percent_range"),
            models.CheckConstraint(condition=(
                (Q(content_type="TEXT", video_file="", video_duration_seconds__isnull=True, video_checksum="") & ~Q(body="")) |
                (Q(content_type="VIDEO", video_duration_seconds__isnull=False, video_duration_seconds__gt=0) & ~Q(video_file="") & ~Q(video_checksum=""))),
                name="lesson_content_fields"),
        ]

    @cached_property
    def _verified_duration_ms(self):
        if self.video_checksum and self._state.db:
            return VideoAssetDuration.objects.using(self._state.db).filter(
                checksum=self.video_checksum,
            ).values_list("duration_ms", flat=True).first()
        return None

    @property
    def playback_duration_seconds(self):
        if self.content_type != self.ContentType.VIDEO or self.video_duration_seconds is None:
            return None
        duration_ms = self._verified_duration_ms
        return Decimal(duration_ms) / 1000 if duration_ms else Decimal(self.video_duration_seconds)

    def get_version_id(self):
        return Module.objects.values_list("training_version_id", flat=True).get(pk=self.module_id)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["module_id"])
        if self.content_type == self.ContentType.TEXT:
            require(bool(self.body.strip()), "Written lessons need nonempty content.")
        elif self.content_type == self.ContentType.VIDEO:
            require(len(self.video_checksum) == 64 and all(c in "0123456789abcdef" for c in self.video_checksum),
                    "Video checksum must be a lowercase SHA-256 digest.")
            if self.video_file:
                try:
                    size = self.video_file.size
                except Exception:
                    size = None
                require(size is not None, "Video file size could not be determined.")
                require(size <= MAX_VIDEO_BYTES, "Video files cannot exceed 2GB.")

                try:
                    video = self.video_file
                    if video.closed:
                        with video.open(mode='rb'):
                            header = video.read(12)
                    else:
                        # Borrow request-owned uploads without closing/deleting them.
                        position = video.tell()
                        try:
                            video.seek(0)
                            header = video.read(12)
                        finally:
                            video.seek(position)
                except Exception:
                    header = b''

                require(has_video_signature(header), "Uploaded file must be a valid video format.")

                ext = self.video_file.name.split(".")[-1].lower()
                require(ext in VIDEO_EXTENSIONS, "Supported video formats are MP4, WebM, and MOV.")


class RoleTrainingRequirement(TimestampedModel):
    job_role = models.ForeignKey("organization.JobRole", on_delete=models.PROTECT, related_name="training_requirements")
    training_version = models.ForeignKey(TrainingVersion, on_delete=models.PROTECT, related_name="role_requirements")
    is_active = models.BooleanField(default=True)
    due_in_days = models.PositiveIntegerField(default=30)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_role_requirements")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["job_role", "training_version"], name="unique_role_training_version")]
        indexes = [models.Index(fields=["job_role", "is_active"], name="role_requirement_active_idx")]

    def lock_parents(self, using):
        from .prerequisites import lock_prerequisite_catalog, require_role_prerequisite_compatibility

        version = TrainingVersion.objects.using(using).select_for_update().get(pk=self.training_version_id)
        if self.is_active:
            lock_prerequisite_catalog(version.training_id, using=using)
            require_role_prerequisite_compatibility(version.training_id, using=using, locked=True)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["job_role_id", "training_version_id"])
        if self.is_active and self.job_role_id and self.training_version_id:
            from organization.models import JobRole
            from .prerequisites import require_role_prerequisite_compatibility

            using = self._state.db or TrainingVersion.objects.db
            version = TrainingVersion.objects.using(using).get(pk=self.training_version_id)
            require(JobRole.objects.using(using).get(pk=self.job_role_id).is_active,
                    "An active requirement needs an active job role.")
            require(version.status == TrainingVersion.Status.PUBLISHED,
                    "Requirements must target a published version.")
            require_role_prerequisite_compatibility(version.training_id, using=using)

    def delete(self, *args, **kwargs):
        protect_delete("Deactivate training requirements instead of deleting them.")


class TrainingAssignment(TimestampedModel):
    class Status(models.TextChoices):
        ASSIGNED = "ASSIGNED", gettext_lazy("Assigned")
        IN_PROGRESS = "IN_PROGRESS", gettext_lazy("In progress")
        COMPLETED = "COMPLETED", gettext_lazy("Completed")
        CANCELLED = "CANCELLED", gettext_lazy("Cancelled")

    class Source(models.TextChoices):
        MANUAL = "MANUAL", "Manual"
        ROLE = "ROLE", "Job role"

    employee = models.ForeignKey("organization.Employee", on_delete=models.PROTECT, related_name="training_assignments")
    training_version = models.ForeignKey(TrainingVersion, on_delete=models.PROTECT, related_name="assignments")
    status = models.CharField(max_length=12, choices=Status, default=Status.ASSIGNED)
    source = models.CharField(max_length=6, choices=Source, default=Source.MANUAL)
    role_requirement = models.ForeignKey(RoleTrainingRequirement, on_delete=models.PROTECT, null=True, blank=True, related_name="assignments")
    department_at_assignment = models.ForeignKey("organization.Department", on_delete=models.PROTECT, related_name="historical_assignments")
    job_role_at_assignment = models.ForeignKey("organization.JobRole", on_delete=models.PROTECT, related_name="historical_assignments")
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="assigned_trainings")
    assigned_at = models.DateTimeField(default=timezone.now)
    due_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True)

    class Meta:
        permissions = [
            ("assign_team_trainingassignment", "Can assign training to reporting hierarchy"),
            ("view_company_aggregate_reports", "Can view company aggregate reports"),
            ("export_company_aggregate_reports", "Can export company aggregate summary"),
            ("view_operational_reports", "Can view operational dashboard and reports"),
            ("export_assignment_reports", "Can export assignment reports"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["employee", "training_version"], name="unique_employee_version"),
            models.CheckConstraint(condition=(Q(source="MANUAL", role_requirement__isnull=True) | Q(source="ROLE", role_requirement__isnull=False)), name="assignment_source_fields"),
            models.CheckConstraint(condition=Q(due_at__isnull=True) | Q(due_at__gte=F("assigned_at")), name="assignment_due_order"),
            models.CheckConstraint(condition=Q(started_at__isnull=True) | Q(started_at__gte=F("assigned_at")), name="assignment_start_order"),
            models.CheckConstraint(condition=(Q(status="COMPLETED", started_at__isnull=False, completed_at__isnull=False, cancelled_at__isnull=True) |
                Q(status="CANCELLED", cancelled_at__isnull=False, completed_at__isnull=True) |
                Q(status__in=["ASSIGNED", "IN_PROGRESS"], completed_at__isnull=True, cancelled_at__isnull=True)), name="assignment_status_dates"),
            models.CheckConstraint(condition=Q(completed_at__isnull=True) | Q(completed_at__gte=F("started_at")), name="assignment_completion_order"),
            models.CheckConstraint(condition=Q(cancelled_at__isnull=True) | Q(cancelled_at__gte=F("assigned_at")), name="assignment_cancel_order"),
        ]
        indexes = [models.Index(fields=["employee", "status"], name="assignment_employee_status_idx"),
                   models.Index(fields=["status", "due_at"], name="assignment_due_idx"),
                   models.Index(fields=["training_version", "status"], name="assignment_version_status_idx")]

    def lock_parents(self, using):
        from organization.models import Employee
        Employee.objects.using(using).select_for_update().get(pk=self.employee_id)
        version = TrainingVersion.objects.using(using).select_for_update().get(pk=self.training_version_id)
        if self._state.adding or (
            self.status != self.Status.CANCELLED
            and type(self).objects.using(using).filter(pk=self.pk, status=self.Status.CANCELLED).exists()
        ):
            from .prerequisites import (
                lock_prerequisite_catalog, require_assignment_prerequisites, require_role_prerequisite_compatibility,
            )

            lock_prerequisite_catalog(version.training_id, using=using)
            if self.source == self.Source.ROLE:
                require_role_prerequisite_compatibility(version.training_id, using=using, locked=True)
            else:
                require_assignment_prerequisites(self.employee_id, version.training_id, using=using, locked=True)

    def clean(self):
        super().clean()
        old = self.original()
        if self.role_requirement_id:
            self.role_requirement = RoleTrainingRequirement.objects.get(pk=self.role_requirement_id)
        self.require_unchanged(old, ["employee_id", "training_version_id", "source", "role_requirement_id",
                                     "department_at_assignment_id", "job_role_at_assignment_id", "assigned_at", "assigned_by_id"])
        if old and old.status == self.Status.COMPLETED:
            self.require_frozen(old)
        if not old or (old.status == self.Status.CANCELLED and self.status != self.Status.CANCELLED):
            from organization.models import Employee
            employee = Employee.objects.get(pk=self.employee_id)
            require(employee.is_active, "Inactive employees cannot receive assignments.")
            from .prerequisites import require_assignment_prerequisites, require_role_prerequisite_compatibility

            using = self._state.db or TrainingVersion.objects.db
            version = TrainingVersion.objects.using(using).get(pk=self.training_version_id)
            require(version.status == TrainingVersion.Status.PUBLISHED,
                    "New or reopened assignments require a published version.")
            if self.source == self.Source.ROLE:
                require_role_prerequisite_compatibility(version.training_id, using=using)
            else:
                require_assignment_prerequisites(self.employee_id, version.training_id, using=using)
            if not old:
                require(self.department_at_assignment_id == employee.department_id and self.job_role_at_assignment_id == employee.job_role_id,
                        "Assignment snapshots must match the employee's current department and role.")
            if self.role_requirement_id:
                require(self.role_requirement.is_active and self.role_requirement.job_role_id == employee.job_role_id,
                        "Role assignment requires an active requirement matching the employee's role.")
        if self.role_requirement_id:
            require(self.role_requirement.training_version_id == self.training_version_id, "Requirement and assignment versions must match.")
        if self.status == self.Status.CANCELLED:
            require(bool(self.cancellation_reason.strip()), "Cancellation requires a reason.")
        if self.status == self.Status.IN_PROGRESS:
            require(self.started_at is not None, "In-progress assignments need a start time.")
        if self.status == self.Status.COMPLETED:
            require(self.pk is not None, "Save an assignment before completing it.")
            blockers = self.completion_blockers()
            require(not blockers, blockers)

    def completion_blockers(self):
        version = TrainingVersion.objects.using(self._state.db).get(pk=self.training_version_id)
        self.training_version = version
        blockers = []
        if not (version.uses_digital_delivery or version.uses_physical_delivery):
            return ["The assignment has an unsupported delivery type."]
        if version.uses_digital_delivery:
            lessons = Lesson.objects.filter(module__training_version=version, is_required=True)
            completed_lessons = self.lesson_progress.filter(completed_at__isnull=False).values("lesson_id")
            if lessons.exclude(pk__in=completed_lessons).exists():
                blockers.append("All required lessons must be completed.")
            from assessments.qualification import qualifying_attempts

            passed_assessments = qualifying_attempts(self.attempts.all()).values("assessment_id")
            if version.assessments.filter(is_required=True).exclude(pk__in=passed_assessments).exists():
                blockers.append("All required assessments must be passed.")
        if version.uses_physical_delivery:
            from .physical_services import qualifying_participation

            if qualifying_participation(self) is None:
                blockers.append("All required physical training components must be completed.")
        return blockers

    def delete(self, *args, **kwargs):
        protect_delete("Cancel assignments instead of deleting history.")


class AssignmentLessonRecord(TimestampedModel):
    class Meta:
        abstract = True

    def lock_parents(self, using):
        TrainingAssignment.objects.using(using).select_for_update().get(pk=self.assignment_id)

    def clean(self):
        super().clean()
        self.require_unchanged(self.original(), ["assignment_id", "lesson_id"])
        self.lesson = Lesson.objects.select_related("module").get(pk=self.lesson_id)
        assignment = TrainingAssignment.objects.select_related("employee").get(pk=self.assignment_id)
        require(self.lesson.module.training_version_id == assignment.training_version_id, "Lesson must belong to the assigned training version.")
        require(assignment.employee.is_active, "Inactive employees cannot record new progress.")
        require(assignment.status in [TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS],
                "Progress requires an open assignment.")

    def delete(self, *args, **kwargs):
        protect_delete("Learning history cannot be deleted.")


def coverage_ranges(ranges, duration):
    """Use only the playable timeline while retaining historical ranges in storage."""
    return [
        [float(start), float(min(Decimal(str(end)), duration))]
        for start, end in ranges if Decimal(str(start)) < duration
    ]


class LessonProgress(AssignmentLessonRecord):
    assignment = models.ForeignKey(TrainingAssignment, on_delete=models.PROTECT, related_name="lesson_progress")
    lesson = models.ForeignKey(Lesson, on_delete=models.PROTECT, related_name="employee_progress")
    started_at = models.DateTimeField(default=timezone.now)
    last_accessed_at = models.DateTimeField(default=timezone.now)
    last_position_seconds = models.DecimalField(max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    watched_ranges = models.JSONField(default=list, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["assignment", "lesson"], name="unique_assignment_lesson"),
                       models.CheckConstraint(condition=Q(last_position_seconds__gte=0), name="progress_position_nonnegative"),
                       models.CheckConstraint(condition=Q(last_accessed_at__gte=F("started_at")), name="progress_access_order"),
                       models.CheckConstraint(condition=Q(completed_at__isnull=True) | Q(completed_at__gte=F("started_at")), name="progress_completion_order")]
        indexes = [models.Index(fields=["assignment", "completed_at"], name="progress_completion_idx")]

    @property
    def playback_ranges(self):
        duration = self.lesson.playback_duration_seconds
        return coverage_ranges(self.watched_ranges, duration) if duration is not None else []

    @property
    def watched_seconds(self):
        return sum((Decimal(str(end)) - Decimal(str(start)) for start, end in self.playback_ranges), Decimal(0))

    @property
    def progress_percent(self):
        if self.lesson.content_type == Lesson.ContentType.TEXT:
            return Decimal(100 if self.completed_at else 0)
        return min(Decimal(100), self.watched_seconds * 100 / self.lesson.playback_duration_seconds)

    @property
    def display_percent(self):
        percent = int(self.progress_percent)
        if self.lesson.content_type == Lesson.ContentType.VIDEO and self.completed_at is None:
            return min(percent, 99)
        return percent

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, ["started_at"])
        if old:
            require(self.last_accessed_at >= old.last_accessed_at, "Last access time cannot move backwards.")
        if old and old.completed_at:
            self.require_unchanged(old, ["completed_at"])
        require(isinstance(self.watched_ranges, list), "Watched ranges must be a list of [start, end] intervals.")
        if self.lesson.content_type == Lesson.ContentType.TEXT:
            require(not self.watched_ranges and self.last_position_seconds == 0, "Written lessons cannot have video progress.")
            return
        duration = self.lesson.playback_duration_seconds
        require(
            0 <= self.last_position_seconds
            and (self.last_position_seconds <= duration or (old and self.last_position_seconds == old.last_position_seconds)),
            "Resume position must fall within the video.",
        )
        previous_end = None
        for interval in self.watched_ranges:
            require(isinstance(interval, list) and len(interval) == 2 and
                    all(type(value) in (int, float) for value in interval), "Each watched interval must contain two numbers.")
            start, end = (Decimal(str(value)) for value in interval)
            require(start.is_finite() and end.is_finite() and 0 <= start < end,
                    "Watched intervals must fall within the video.")
            if end > duration:
                # Earlier whole-second accounting may have recorded values beyond the measured end.
                # Retain that history, but reject any new coverage outside the verified media.
                require(old and any(
                    Decimal(str(old_start)) <= max(start, duration) and Decimal(str(old_end)) >= end
                    for old_start, old_end in old.watched_ranges
                ), "Watched intervals must fall within the video.")
            require(previous_end is None or start > previous_end, "Watched intervals must be ordered and merged, without overlaps or touching endpoints.")
            previous_end = end
        if old:
            for old_start, old_end in old.watched_ranges:
                require(any(start <= old_start and end >= old_end for start, end in self.watched_ranges),
                        "Previously recorded video coverage cannot be discarded.")
        if self.completed_at and not (old and old.completed_at):
            require(self.progress_percent >= self.lesson.minimum_watch_percent, "Video coverage is below the completion threshold.")


class VideoWatchSession(AssignmentLessonRecord):
    assignment = models.ForeignKey(TrainingAssignment, on_delete=models.PROTECT, related_name="video_watch_sessions")
    lesson = models.ForeignKey(Lesson, on_delete=models.PROTECT, related_name="watch_sessions")
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    starting_position_seconds = models.DecimalField(max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    ending_position_seconds = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True, validators=[MinValueValidator(0)])
    active_watch_seconds = models.DecimalField(max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    completed_normally = models.BooleanField(default=False)
    session_identifier = models.CharField(max_length=128, blank=True)
    device_identifier = models.CharField(max_length=128, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(starting_position_seconds__gte=0, active_watch_seconds__gte=0), name="watch_session_nonnegative"),
            models.CheckConstraint(condition=Q(ending_position_seconds__isnull=True) | Q(ending_position_seconds__gte=0), name="watch_session_end_position"),
            models.CheckConstraint(condition=Q(ended_at__isnull=True) | Q(ended_at__gte=F("started_at")), name="watch_session_time_order"),
            models.CheckConstraint(condition=Q(completed_normally=False) | Q(ended_at__isnull=False), name="watch_session_normal_end"),
            models.CheckConstraint(condition=Q(ended_at__isnull=True) | Q(ending_position_seconds__isnull=False), name="watch_session_end_required"),
        ]
        indexes = [models.Index(fields=["assignment", "lesson", "started_at"], name="watch_session_history_idx"),
                   models.Index(fields=["session_identifier"], name="watch_session_identifier_idx")]

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, ["started_at", "starting_position_seconds", "session_identifier", "device_identifier"])
        if old and old.ended_at:
            self.require_frozen(old)
        if old:
            require(self.active_watch_seconds >= old.active_watch_seconds, "Active watch time cannot decrease.")
        require(self.lesson.content_type == Lesson.ContentType.VIDEO, "Watch sessions require a video lesson.")
        duration = self.lesson.playback_duration_seconds
        require(0 <= self.starting_position_seconds and (self.starting_position_seconds <= duration or bool(old)),
                "Starting position must fall within the video.")
        if self.ending_position_seconds is not None:
            require(
                0 <= self.ending_position_seconds
                and (self.ending_position_seconds <= duration or (old and self.ending_position_seconds == old.ending_position_seconds)),
                "Ending position must fall within the video.",
            )
        if self.ended_at:
            elapsed = Decimal(str((self.ended_at - self.started_at).total_seconds()))
            require(
                0 <= self.active_watch_seconds <= elapsed + VIDEO_HEARTBEAT_TOLERANCE,
                "Active watch time cannot exceed elapsed session time and heartbeat tolerance.",
            )
        # Seeking backwards is allowed. Session duration is not unique content coverage.


# Register curriculum translations and physical-training models with the training app.
from .localization_models import TrainingVersionTranslation  # noqa: E402, F401
from .physical_models import PhysicalTrainingParticipant, PhysicalTrainingSession, PracticalEvaluation  # noqa: E402, F401
from . import delivery_models  # noqa: E402, F401
