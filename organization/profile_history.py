"""Read existing learning and reporting data within established portal scopes."""

from accounts.website_access import website_account_is_eligible
from certifications.models import Certificate


PROFILE_SECTION_LIMIT = 20


def employee_team(employee, visible_employees):
    """Show direct reports only when their employee profiles are in scope."""
    reports = employee.direct_reports.filter(pk__in=visible_employees.order_by().values("pk"))
    members = reports.only("display_name", "designation", "is_active").order_by("display_name", "pk")
    return {"count": reports.count(), "members": list(members[:PROFILE_SECTION_LIMIT])}


def _practical_history(assignments):
    """Project the newest participant-visible practical results in one bounded query."""
    from django.db.models import F

    from training.models import PhysicalTrainingParticipant, PracticalEvaluation, TrainingVersion

    rows = (
        PhysicalTrainingParticipant.objects.filter(
            assignment__in=assignments,
            assignment__training_version__delivery_type__in=(
                TrainingVersion.DeliveryType.PHYSICAL,
                TrainingVersion.DeliveryType.HYBRID,
            ),
            assignment__training_version__practical_maximum_marks__isnull=False,
            session__training_version_id=F("assignment__training_version_id"),
        )
        .order_by("-session__scheduled_at", "-pk")
        .values(
            "assignment__training_version__training__catalog_title",
            "assignment__training_version__title",
            "assignment__training_version__practical_passing_marks",
            "session__scheduled_at",
            "attendance",
            "practical_evaluation__status",
            "practical_evaluation__marks_obtained",
            "practical_evaluation__checklist_passed",
        )[:PROFILE_SECTION_LIMIT]
    )
    history = []
    for row in rows:
        status = row["practical_evaluation__status"] or PracticalEvaluation.Status.PENDING
        passed = None
        if status == PracticalEvaluation.Status.FINALIZED:
            marks = row["practical_evaluation__marks_obtained"]
            minimum = row["assignment__training_version__practical_passing_marks"]
            passed = (
                marks is not None
                and minimum is not None
                and marks >= minimum
                and row["practical_evaluation__checklist_passed"] is not False
            )
        history.append(
            {
                "training": row["assignment__training_version__training__catalog_title"],
                "training_version": row["assignment__training_version__title"],
                "scheduled_at": row["session__scheduled_at"],
                "status": status,
                "passed": passed,
                "attendance": row["attendance"],
            }
        )
    return history


def employee_learning_history(user, employee):
    """Keep assignment oversight and certificate-document privileges separate."""
    # Report and assignment views import the organization views during URL setup.
    from reports.queries import (
        assignment_metrics, can_view_operational_reports, recent_attempts, report_employee_scope,
    )
    from training.views import assignment_scope, has_active_learner_identity

    history = {
        "can_view_assignments": False,
        "metrics": None,
        "assignments": [],
        "attempts": [],
        "practical_evaluations": [],
        "can_view_certificates": False,
        "certificates": [],
        "limit": PROFILE_SECTION_LIMIT,
    }
    if not website_account_is_eligible(user):
        return history

    is_owner = employee.is_active and employee.user_id == user.pk
    roles = user.groups.values_list("name", flat=True)
    if (
        can_view_operational_reports(user)
        or (is_owner and roles.filter(name__in=("Employee", "Manager", "Trainer", "Supervisor")).exists())
        or (roles.filter(name="Manager").exists() and has_active_learner_identity(user))
    ):
        scoped_employees = (
            report_employee_scope(user)
            if can_view_operational_reports(user)
            else assignment_scope(user)
        )
        if scoped_employees.filter(pk=employee.pk).exists():
            assignment_queryset = employee.training_assignments.filter(employee__in=scoped_employees)
            assignment_queryset = assignment_queryset.select_related("training_version__training").order_by(
                "-assigned_at", "-pk",
            )
            metrics = assignment_metrics(assignment_queryset)
            assignments = list(assignment_queryset[:PROFILE_SECTION_LIMIT])
            practical_evaluations = _practical_history(assignment_queryset)
            history.update(
                can_view_assignments=True,
                metrics=metrics,
                assignments=assignments,
                practical_evaluations=practical_evaluations[:PROFILE_SECTION_LIMIT],
                attempts=list(recent_attempts(
                    assignment_queryset, limit=PROFILE_SECTION_LIMIT, include_pending_review=True,
                )),
            )

    can_open_certificate = is_owner or user.has_perm("certifications.view_certificate")
    if can_open_certificate or history["can_view_assignments"]:
        certificates = Certificate.objects.filter(assignment__employee_id=employee.pk).order_by("-issued_at", "-pk")
        fields = ("training_title_snapshot", "issued_at", "revoked_at")
        if can_open_certificate:
            fields += ("pk", "certificate_number")
        history["can_view_certificates"] = True
        history["certificates"] = [
            {
                "pk": row.get("pk"),
                "number": row.get("certificate_number"),
                "title": row["training_title_snapshot"],
                "issued_at": row["issued_at"],
                "revoked_at": row["revoked_at"],
            }
            for row in certificates.values(*fields)[:PROFILE_SECTION_LIMIT]
        ]

    return history


def employee_profile_data(user, employee):
    """Project profile sections through the same scopes and field permissions as the portal."""
    from .competency_services import competency_matrix, matrix_employees
    from .performance_services import VIEW_EVALUATIONS, visible_evaluations
    from .profile_access import can_view_private_profile

    learning = employee_learning_history(user, employee)
    can_view_competencies = matrix_employees(user, employee_id=employee.pk).exists()
    performance_visible = user.has_perm(VIEW_EVALUATIONS)
    private_profile = None

    if can_view_private_profile(user):
        private_profile = {
            "date_of_birth": employee.date_of_birth,
            "age": employee.age,
            "personal_email": employee.personal_email,
            "personal_phone": employee.personal_phone,
            "qualifications": list(employee.qualifications.all()),
            "experiences": list(employee.experiences.all()),
        }

    return {
        "learning": learning,
        "private_profile": private_profile,
        "competencies_visible": can_view_competencies,
        "competencies": (
            competency_matrix(user, employee_id=employee.pk) if can_view_competencies else []
        ),
        "performance_visible": performance_visible,
        "performance_history": (
            list(visible_evaluations(user).filter(employee=employee).order_by(
                "-period_end", "-pk",
            )[:5])
            if performance_visible else []
        ),
    }
