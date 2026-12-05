from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from accounts.lifecycle_authorization import share_locked_first
from assessments.models import Assessment
from assessments.qualification import qualifying_attempts
from audit.services import record_event
from organization.models import Employee
from training.models import TrainingAssignment, TrainingVersion
from training.physical_services import qualifying_participation

from .models import Certificate, CertificateConfiguration


def _qualifications(assignment, version):
    final_attempt = None
    physical_participation = None
    if version.uses_digital_delivery:
        final_attempt = qualifying_attempts(assignment.attempts.filter(
            assessment__training_version=version, assessment__kind=Assessment.Kind.FINAL,
        )).order_by("-submitted_at", "-pk").first()
        if final_attempt is None:
            return None
    if version.uses_physical_delivery:
        physical_participation = qualifying_participation(assignment)
        if physical_participation is None:
            return None
    if not (final_attempt or physical_participation):
        return None
    return final_attempt, physical_participation


def assignment_certificate_status(assignment):
    certificate = Certificate.objects.filter(assignment=assignment).only("id", "revoked_at").first()
    if certificate:
        return {"status": "revoked" if certificate.revoked_at else "issued", "certificate_id": certificate.pk}
    version = assignment.training_version
    if (
        assignment.status != TrainingAssignment.Status.COMPLETED or not assignment.employee.is_active
        or not _qualifications(assignment, version)
    ):
        status = "not_eligible"
    elif version.uses_premium_certificate and not CertificateConfiguration.objects.filter(
        pk=1, active_design__isnull=False,
    ).exists():
        status = "pending_configuration"
    else:
        status = "ready"
    return {"status": status, "certificate_id": None}


@transaction.atomic
def issue_completed_assignment_certificate(assignment_id, actor=None, *, learner_claim=False):
    assignment_ref = TrainingAssignment.objects.values("employee_id", "training_version_id").filter(pk=assignment_id).first()
    if assignment_ref is None:
        if learner_claim:
            raise Http404
        raise TrainingAssignment.DoesNotExist
    employee = Employee.objects.select_for_update().get(pk=assignment_ref["employee_id"])
    version = TrainingVersion.objects.select_for_update().get(pk=assignment_ref["training_version_id"])
    assignment = TrainingAssignment.objects.select_for_update().get(pk=assignment_id)
    if learner_claim:
        if not getattr(actor, "is_authenticated", False) or not employee.is_active or employee.user_id != actor.pk:
            raise Http404
        actor = share_locked_first(get_user_model().objects.using(assignment._state.db).filter(
            pk=actor.pk, is_active=True,
        ))
        if actor is None:
            raise PermissionDenied
    if assignment.status != TrainingAssignment.Status.COMPLETED or not employee.is_active:
        return None

    existing = Certificate.objects.filter(assignment=assignment).first()
    if existing:
        return existing

    evidence = _qualifications(assignment, version)
    if evidence is None:
        return None
    final_attempt, physical_participation = evidence
    design_fields = {}
    if version.uses_premium_certificate:
        design_id = CertificateConfiguration.objects.select_for_update().filter(pk=1).values_list(
            "active_design_id", flat=True,
        ).first()
        if design_id is None:
            return None
        from training.localization import approved_hindi_content

        design_fields = {
            "design_id": design_id,
            "completed_on_snapshot": timezone.localdate(assignment.completed_at),
            "training_title_hi_snapshot": (approved_hindi_content(version) or {}).get("version.title", ""),
        }

    certificate = Certificate.objects.create(
        certificate_number=f"GN-{uuid4().hex.upper()}",
        assignment=assignment,
        training_version=version,
        qualifying_final_attempt=final_attempt,
        qualifying_physical_participation=physical_participation,
        issued_at=timezone.now(),
        employee_code_snapshot=employee.employee_code,
        employee_name_snapshot=employee.display_name,
        training_title_snapshot=version.title,
        version_number_snapshot=version.version_number,
        issued_by=actor if getattr(actor, "is_authenticated", False) else None,
        **design_fields,
    )
    record_event(
        actor,
        "certifications.certificate.issued",
        certificate,
        after={
            "certificate_number": certificate.certificate_number,
            "assignment_id": assignment.pk,
            "training_version_id": version.pk,
            "design_id": certificate.design_id,
        },
    )
    return certificate