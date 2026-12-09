from config.model_utils import is_unsaved_model
from reports.queries import (
    can_view_company_aggregate_reports,
    can_view_departmental_summary,
    can_view_detailed_assignment_reports,
    can_view_hr_dashboard,
    can_view_md_dashboard,
    dashboard_mode,
    dashboard_role,
)
from organization.models import Employee
from organization.org_chart import can_view_organization_chart
from training.permissions import can_assign_company_training, can_assign_team_training


def _can_view_certificates(user):
    if is_unsaved_model(user):
        return False
    return bool(
        user.has_perm("certifications.view_certificate")
        or Employee.objects.filter(user=user, is_active=True).exists()
    )


def shell_navigation(request):
    user = getattr(request, "user", None)
    if (
        not user
        or not getattr(user, "is_authenticated", False)
        or getattr(user, "is_active", None) is False
    ):
        return {
            "shell_role": None,
            "shell_dashboard_mode": None,
            "shell_can_view_certificates": False,
            "shell_can_view_assignments": False,
            "shell_can_view_assignment_report": False,
            "shell_can_view_departmental_summary": False,
            "shell_can_view_md_dashboard": False,
            "shell_can_view_hr_dashboard": False,
            "shell_can_view_org_chart": False,
        }
    role = dashboard_role(user)
    if not (hasattr(user, "is_active") and hasattr(user, "groups")):
        return {
            "shell_role": role,
            "shell_dashboard_mode": role,
            "shell_can_view_certificates": _can_view_certificates(user),
            "shell_can_view_assignments": False,
            "shell_can_view_assignment_report": False,
            "shell_can_view_departmental_summary": False,
            "shell_can_view_md_dashboard": False,
            "shell_can_view_hr_dashboard": False,
            "shell_can_view_org_chart": False,
        }
    return {
        "shell_role": role,
        "shell_dashboard_mode": dashboard_mode(user),
        "shell_can_view_certificates": _can_view_certificates(user),
        "shell_can_view_assignments": (
            can_assign_company_training(user) or can_assign_team_training(user)
        ),
        "shell_can_view_assignment_report": can_view_detailed_assignment_reports(user),
        "shell_can_view_departmental_summary": can_view_departmental_summary(user),
        "shell_can_view_md_dashboard": can_view_md_dashboard(user),
        "shell_can_view_hr_dashboard": can_view_hr_dashboard(user),
        "shell_can_view_org_chart": can_view_organization_chart(user),
    }
