"""Reconcile assignment completion after authoritative learning or physical evidence."""

from django.db import transaction
from django.utils import timezone

from audit.services import record_event
from notifications.models import Notification
from notifications.services import create_assignment_notification
from organization.models import Employee
from training.models import TrainingAssignment, TrainingVersion


@transaction.atomic
def reconcile_assignment(assignment_id, actor=None, *, physical_activity=False):
    from certifications.services import issue_completed_assignment_certificate

    # Match learning, assessment, and physical writes before acquiring the assignment.
    reference = TrainingAssignment.objects.values("employee_id", "training_version_id").get(pk=assignment_id)
    employee = Employee.objects.select_for_update().get(pk=reference["employee_id"])
    version = TrainingVersion.objects.select_for_update().get(pk=reference["training_version_id"])
    assignment = TrainingAssignment.objects.select_for_update().get(pk=assignment_id)
    if not employee.is_active or version.status not in (
        TrainingVersion.Status.PUBLISHED, TrainingVersion.Status.RETIRED,
    ):
        return
    if assignment.status == TrainingAssignment.Status.COMPLETED:
        issue_completed_assignment_certificate(assignment.pk)
        return
    if assignment.status not in (
        TrainingAssignment.Status.ASSIGNED, TrainingAssignment.Status.IN_PROGRESS,
    ):
        return

    now = timezone.now()
    if assignment.completion_blockers():
        if physical_activity and version.uses_physical_delivery and assignment.status == TrainingAssignment.Status.ASSIGNED:
            assignment.status = TrainingAssignment.Status.IN_PROGRESS
            assignment.started_at = assignment.started_at or now
            assignment.save()
        return

    previous_status = assignment.status
    assignment.status = TrainingAssignment.Status.COMPLETED
    assignment.started_at = assignment.started_at or now
    assignment.completed_at = now
    assignment.save()
    record_event(
        actor,
        "training.trainingassignment.completed",
        assignment,
        before={"status": previous_status},
        after={"status": assignment.status, "completed_at": now.isoformat()},
    )
    issue_completed_assignment_certificate(assignment.pk, actor=actor)
    create_assignment_notification(assignment.pk, Notification.EventType.COMPLETED)
