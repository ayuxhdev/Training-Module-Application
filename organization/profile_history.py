"""Read existing learning and reporting data within established portal scopes."""

from accounts.website_access import website_account_is_eligible
from certifications.models import Certificate


PROFILE_SECTION_LIMIT = 20


def employee_team(employee, visible_employees):
    """Show direct reports only when their employee profiles are in scope."""
    reports = employee.direct_reports.filter(pk__in=visible_employees.order_by().values("pk"))
    members = reports.only("display_name", "designation", "is_active").order_by("display_name", "pk")
    return {"count": reports.count(), "members": list(members[:PROFILE_SECTION_LIMIT])}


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
            assignments = employee.training_assignments.filter(employee__in=scoped_employees)
            history.update(
                can_view_assignments=True,
                metrics=assignment_metrics(assignments),
                assignments=list(assignments.select_related("training_version__training").order_by(
                    "-assigned_at", "-pk",
                )[:PROFILE_SECTION_LIMIT]),
                attempts=list(recent_attempts(
                    assignments, limit=PROFILE_SECTION_LIMIT, include_pending_review=True,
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
