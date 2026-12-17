"""Version-pinned physical sessions and completion evidence."""

from datetime import datetime
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from config.model_utils import TimestampedModel, protect_delete, require
from organization.models import Employee

from .delivery_models import convert_responses
from .models import TrainingAssignment, TrainingVersion


class PhysicalTrainingSession(TimestampedModel):
    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    training_version = models.ForeignKey(
        TrainingVersion, on_delete=models.PROTECT, related_name="physical_sessions",
    )
    scheduled_at = models.DateTimeField()
    ends_at = models.DateTimeField(blank=True, null=True)
    location = models.CharField(max_length=200)
    trainer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="physical_training_sessions",
    )
    instructions = models.TextField(blank=True)
    remarks = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=Status, default=Status.SCHEDULED)

    class Meta:
        ordering = ["scheduled_at", "pk"]
        permissions = [
            ("manage_physical_sessions", "Can manage physical training sessions and participants"),
            ("record_physical_attendance", "Can record physical training attendance"),
            ("record_practical_evaluation", "Can record practical training evaluations"),
        ]

    def lock_parents(self, using):
        self.training_version = TrainingVersion.objects.using(using).select_for_update().get(pk=self.training_version_id)

    def clean(self):
        super().clean()
        old = self.original()
        version = self.training_version
        # Retirement stops new assignments. It does not strand existing learners.
        require(version.uses_physical_delivery and version.status in (version.Status.PUBLISHED, version.Status.RETIRED),
                "Sessions require a published or retired physical or hybrid version.")
        require(bool(self.location.strip()), "Enter a location.")
        if self.ends_at is not None:
            require(_valid_time(self.ends_at) and _valid_time(self.scheduled_at) and self.ends_at > self.scheduled_at,
                    _("Enter an end time after the session starts."))
        self.require_unchanged(old, ["training_version_id"])
        if old and old.status != self.Status.SCHEDULED:
            self.require_frozen(old)
        if old and self.participants.filter(
            ~Q(attendance=PhysicalTrainingParticipant.Attendance.NOT_RECORDED)
            | Q(practical_evaluation__isnull=False)
        ).exists():
            self.require_unchanged(old, ["scheduled_at", "ends_at", "location", "trainer_id", "instructions"])
            require(self.status != self.Status.CANCELLED, "A session with recorded attendance or evaluations cannot be cancelled.")
        if self.status == self.Status.COMPLETED:
            require(_valid_time(self.scheduled_at) and self.scheduled_at <= timezone.now(),
                    "A session cannot be completed before it starts.")

    def delete(self, *args, **kwargs):
        protect_delete("Cancel a physical training session instead of deleting its history.")


class PhysicalSessionCreationReceipt(models.Model):
    """A successful native scheduling request, committed with its session and audit."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    fingerprint = models.CharField(max_length=64)
    session = models.OneToOneField(PhysicalTrainingSession, on_delete=models.PROTECT)

    class Meta:
        default_permissions = ()
        constraints = [models.UniqueConstraint(fields=("actor", "request_id"), name="physical_create_actor_request")]


def lock_physical_assignment(assignment_id, using):
    ref = TrainingAssignment.objects.using(using).values("employee_id", "training_version_id").get(pk=assignment_id)
    employee = Employee.objects.using(using).select_for_update().get(pk=ref["employee_id"])
    version = TrainingVersion.objects.using(using).select_for_update().get(pk=ref["training_version_id"])
    assignment = TrainingAssignment.objects.using(using).select_for_update().get(pk=assignment_id)
    assignment.employee = employee
    assignment.training_version = version
    return assignment


def _valid_time(value):
    return isinstance(value, datetime) and timezone.is_aware(value)


def _valid_evidence_time(value, session):
    return _valid_time(value) and _valid_time(session.scheduled_at) and session.scheduled_at <= value <= timezone.now()


class PhysicalTrainingParticipant(TimestampedModel):
    class Attendance(models.TextChoices):
        NOT_RECORDED = "NOT_RECORDED", "Not recorded"
        PRESENT = "PRESENT", "Present"
        ABSENT = "ABSENT", "Absent"

    session = models.ForeignKey(PhysicalTrainingSession, on_delete=models.PROTECT, related_name="participants")
    assignment = models.ForeignKey(
        TrainingAssignment, on_delete=models.PROTECT, related_name="physical_participations",
    )
    attendance = models.CharField(max_length=12, choices=Attendance, default=Attendance.NOT_RECORDED)
    attendance_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="recorded_physical_attendance",
    )
    attendance_recorded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session", "assignment"], name="unique_physical_session_assignment"),
            models.CheckConstraint(condition=(
                Q(attendance="NOT_RECORDED", attendance_by__isnull=True, attendance_recorded_at__isnull=True)
                | Q(attendance__in=["PRESENT", "ABSENT"], attendance_by__isnull=False, attendance_recorded_at__isnull=False)
            ), name="physical_attendance_evidence"),
        ]

    def lock_parents(self, using):
        self.assignment = lock_physical_assignment(self.assignment_id, using)
        self.session = PhysicalTrainingSession.objects.using(using).select_for_update().get(pk=self.session_id)

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, ["session_id", "assignment_id"])
        assignment = self.assignment
        session = self.session
        require(assignment.training_version_id == session.training_version_id,
                "Assignment and physical session must belong to the same training version.")
        require(assignment.employee.is_active and assignment.status in (assignment.Status.ASSIGNED, assignment.Status.IN_PROGRESS),
                "Physical training changes require an active employee with an open assignment.")
        require(session.status != session.Status.CANCELLED, "A cancelled session cannot be changed.")
        if not old:
            require(session.status == session.Status.SCHEDULED, "Add participants only to scheduled sessions.")
        if old and old.attendance != self.Attendance.NOT_RECORDED:
            require(self.attendance != self.Attendance.NOT_RECORDED, "Recorded attendance cannot be erased.")
        if self.attendance != self.Attendance.NOT_RECORDED:
            require(self.attendance_by_id and assignment.employee.user_id != self.attendance_by_id,
                    "The learner cannot record their own attendance.")
            require(_valid_evidence_time(self.attendance_recorded_at, session),
                    "Attendance can be recorded only after the session starts.")

    def delete(self, *args, **kwargs):
        protect_delete("Physical training participation records cannot be deleted.")


class PracticalEvaluation(TimestampedModel):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        FINALIZED = "FINALIZED", "Finalized"

    participant = models.OneToOneField(
        PhysicalTrainingParticipant, on_delete=models.PROTECT, related_name="practical_evaluation",
    )
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    marks_obtained = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)],
    )
    remarks = models.TextField(blank=True)
    evaluator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="physical_practical_evaluations",
    )
    evaluated_at = models.DateTimeField()
    checklist_answers = models.JSONField(default=dict, blank=True)
    checklist_passed = models.BooleanField(null=True, blank=True, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(marks_obtained__isnull=True) | Q(marks_obtained__gte=0),
                name="practical_marks_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(status="PENDING") | Q(status="FINALIZED", marks_obtained__isnull=False),
                name="practical_final_marks_required",
            ),
        ]

    @property
    def passed(self):
        minimum = self.participant.session.training_version.practical_passing_marks
        return (
            self.status == self.Status.FINALIZED
            and self.marks_obtained is not None
            and minimum is not None
            and self.marks_obtained >= minimum
            and self.checklist_passed is not False
        )

    def lock_parents(self, using):
        participant = PhysicalTrainingParticipant.objects.using(using).get(pk=self.participant_id)
        participant.lock_parents(using)
        self.participant = PhysicalTrainingParticipant.objects.using(using).select_for_update().get(pk=participant.pk)
        self.participant.assignment = participant.assignment
        self.participant.session = participant.session

    def clean(self):
        super().clean()
        old = self.original()
        self.require_unchanged(old, ["participant_id"])
        participant = self.participant
        assignment = participant.assignment
        session = participant.session
        version = session.training_version
        require(assignment.employee.is_active and assignment.status in (assignment.Status.ASSIGNED, assignment.Status.IN_PROGRESS),
                "Practical evaluation requires an active employee with an open assignment.")
        require(assignment.training_version_id == session.training_version_id and session.status != session.Status.CANCELLED,
                "Practical evaluation requires an eligible participant and session.")
        require(version.requires_practical_evaluation, "This version has no practical evaluation configured.")
        require(self.evaluator_id and assignment.employee.user_id != self.evaluator_id,
                "The learner cannot grade their own practical evaluation.")
        require(_valid_evidence_time(self.evaluated_at, session),
                "Practical evaluations can be recorded only after the session starts.")
        if old and old.status == self.Status.FINALIZED:
            require(self.status == self.Status.FINALIZED, "A finalized evaluation cannot be reopened.")
            self.require_unchanged(old, ["checklist_answers"])
        criteria = list(version.practical_checklist.all())
        checklist_passed = convert_responses(criteria, self.checklist_answers, require_complete=self.status == self.Status.FINALIZED)
        self.checklist_passed = checklist_passed if criteria else None
        if self.status == self.Status.FINALIZED:
            require(self.marks_obtained is not None, "Enter marks before finalizing the evaluation.")
        if self.marks_obtained is not None:
            require(isinstance(self.marks_obtained, Decimal) and self.marks_obtained.is_finite()
                    and 0 <= self.marks_obtained <= version.practical_maximum_marks,
                    "Marks must be between zero and the version's configured maximum.")

    def delete(self, *args, **kwargs):
        protect_delete("Correct practical evaluation records instead of deleting their history.")
